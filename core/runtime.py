from __future__ import annotations

import asyncio
import json
import os
import shutil
import subprocess
import sys
import threading
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

from sqlalchemy import select, update

from .db import session_scope
from .runtime_guards import check_bot_policy, runtime_environment, RuntimeGuardError
from .app_logging import record_log, redact_log_value
from .models import (
    BaleBotIdentity, BotActivationNotice, Order, RuntimeCommand, SalesMessage,
    Subscription, Tenant,
)
from .bale import default_client_factory
from .cache import cleanup_expired_property_cache
from .security import decrypt_token
from .property_sources import default_source_config, read_source_config, write_source_config
from .search_link_cache import refresh_pending_search_links
from .reporter import retry_failed_reports
from .publishing import process_due_jobs
from .settings import LOCAL_MINIAPP_MOCKS
from .user_directory import insert_once


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def config_of(tenant: Tenant) -> dict:
    try:
        value = json.loads(tenant.config_json or "{}")
        return value if isinstance(value, dict) else {}
    except json.JSONDecodeError:
        return {}


def save_config(tenant: Tenant, value: dict) -> None:
    tenant.config_json = json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def _subscription_block_reason(db, tenant: Tenant) -> str | None:
    """Central runtime keeps sales bots available for sales, but gates advisor bots.

    A missing subscription is left alone for legacy/external tenants. Once a
    subscription exists, only an active, non-expired subscription permits a
    centrally managed advisor process to start.
    """
    bot_type = getattr(tenant, "bot_type", "advisor")
    if bot_type != "advisor":
        return None
    subscriptions = db.scalars(select(Subscription).where(Subscription.bot_id == tenant.bot_id)).all()
    if not subscriptions:
        return None
    current = datetime.now(timezone.utc)
    for item in subscriptions:
        if item.status == "active" and item.ends_at:
            end = item.ends_at
            if end.tzinfo is None:
                end = end.replace(tzinfo=timezone.utc)
            if end > current:
                return None
    return "اشتراک بات فعال نیست یا منقضی شده است"


def set_runtime(tenant: Tenant, *, desired: str | None = None, actual: str | None = None, error: str | None = None, startup: str | None = None, poll: str | None = None) -> dict:
    value = config_of(tenant)
    if desired is not None:
        value["desired_status"] = desired
    if actual is not None:
        value["runtime_status"] = actual
    if error is not None:
        value["last_runtime_error"] = error
    elif actual in {"running", "stopped"}:
        value["last_runtime_error"] = ""
    if startup is not None:
        value["startup_at"] = startup
    if poll is not None:
        value["last_successful_poll_at"] = poll
        value["last_successful_connection_at"] = poll
    save_config(tenant, value)
    return value


class RuntimeSupervisor:
    """Single-process supervisor. The DB command queue makes web and worker independent."""

    def __init__(self, *, launcher=None, base_dir: Path | None = None):
        self.base_dir = base_dir or Path(__file__).resolve().parent.parent
        deployment = runtime_environment()
        self.runtime_dir = self.base_dir / "runtime_data"
        if deployment != "production":
            self.runtime_dir = self.runtime_dir / deployment
        self.runtime_dir.mkdir(parents=True, exist_ok=True)
        self.launcher = launcher or self._launch
        self.processes: dict[str, subprocess.Popen] = {}
        self.identity_processes: dict[str, str] = {}
        self.locks: dict[str, asyncio.Lock] = {}
        self.event_offsets: dict[str, int] = {}
        self.restart_failures: dict[str, int] = {}
        self.restart_after: dict[str, float] = {}
        self._diagnostic_threads: dict[str, threading.Thread] = {}

    def _lock(self, bot_id: str) -> asyncio.Lock:
        return self.locks.setdefault(bot_id, asyncio.Lock())

    @staticmethod
    def _eligible_bot_ids_in_session(db) -> set[str]:
        eligible = set()
        for tenant in db.scalars(select(Tenant)).all():
            try:
                check_bot_policy(tenant.bot_id, tenant.environment)
            except RuntimeGuardError:
                continue
            eligible.add(tenant.bot_id)
        return eligible

    def eligible_bot_ids(self) -> set[str]:
        with session_scope() as db:
            return self._eligible_bot_ids_in_session(db)

    def _prepare_env(self, tenant: Tenant, token: str) -> dict[str, str]:
        check_bot_policy(tenant.bot_id, tenant.environment)
        data_dir = self.runtime_dir / tenant.bot_id
        data_dir.mkdir(parents=True, exist_ok=True)
        receipt_root = Path(os.getenv("RECEIPT_STORAGE_ROOT", str(self.runtime_dir)))
        if not receipt_root.is_absolute():
            receipt_root = self.base_dir / receipt_root
        receipt_dir = receipt_root / getattr(tenant, "environment", "test") / "receipts"
        receipt_dir.mkdir(parents=True, exist_ok=True)
        config_path = data_dir / "config.json"
        source_path = data_dir / "source_config.json"
        source_config = self.base_dir / "config.json"
        stored_type = getattr(tenant, "bot_type", "")
        tenant_config = config_of(tenant)
        bot_type = stored_type if stored_type in {"advisor", "sales"} else tenant_config.get("bot_type", "advisor")
        if bot_type != "sales":
            bot_type = "advisor"
        contact_config = tenant_config
        configured_source = tenant_config.get("property_source")
        if isinstance(configured_source, dict):
            source_snapshot = write_source_config(source_path, configured_source)
        elif source_path.exists():
            source_snapshot = read_source_config(source_path)
        else:
            source_snapshot = write_source_config(source_path, default_source_config())
        config_preexisting = config_path.exists()
        if not config_preexisting:
            source = {}
            if source_config.exists():
                try:
                    source = json.loads(source_config.read_text(encoding="utf-8"))
                except (OSError, json.JSONDecodeError):
                    source = {}
            if bot_type == "sales":
                source["admins"] = []
                source["main_menu"] = [{"title": "🏷️ ثبت ملک برای فروش", "action": "menu_sale"}]
            elif bot_type == "advisor":
                owner_id = contact_config.get("bale_owner_id")
                if owner_id:
                    # Build this record from the tenant profile only.  Do not
                    # inherit a name/phone/chat_id from the shared base config.
                    primary = {"user_id": int(owner_id), "chat_id": int(contact_config.get("bale_owner_chat_id") or owner_id), "is_primary": True}
                    if contact_config.get("advisor_name"):
                        primary["name"] = str(contact_config["advisor_name"]).strip()
                    if contact_config.get("advisor_phone"):
                        primary["phone"] = str(contact_config["advisor_phone"]).strip()
                    source["admins"] = [primary]
                elif contact_config.get("advisor_name") or contact_config.get("advisor_phone"):
                    source["admins"] = [{"name": str(contact_config.get("advisor_name") or "").strip(), "phone": str(contact_config.get("advisor_phone") or "").strip(), "is_primary": True}]
            config_path.write_text(json.dumps(source, ensure_ascii=False, indent=2), encoding="utf-8")
        if bot_type == "advisor" and config_path.exists():
            try:
                live_config = json.loads(config_path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                live_config = {}
            # Never derive contact identity from the bot display name.  A
            # missing owner profile must remain missing instead of leaking a
            # bot title or a copied admin from the shared base config.
            advisor_name = str(contact_config.get("advisor_name") or "").strip()
            advisor_phone = str(contact_config.get("advisor_phone") or "").strip()
            primary = {"is_primary": True}
            if advisor_name:
                primary["name"] = advisor_name
            else:
                primary.pop("name", None)
            if advisor_phone:
                primary["phone"] = advisor_phone
            else:
                primary.pop("phone", None)
            owner_id = contact_config.get("bale_owner_id")
            if owner_id:
                primary["user_id"] = int(owner_id)
                primary["chat_id"] = int(contact_config.get("bale_owner_chat_id") or owner_id)
            else:
                # Do not retain an admin id copied from the shared base
                # config when this tenant has no configured owner mapping.
                primary.pop("chat_id", None)
                primary.pop("user_id", None)
            live_config["admins"] = [primary] if len(primary) > 1 else []
            config_path.write_text(json.dumps(live_config, ensure_ascii=False, indent=2), encoding="utf-8")
        if tenant.bot_id == "tenant_001":
            for filename in ("users.jsonl", "messages.jsonl", "leads.jsonl"):
                source_file = self.base_dir / filename
                target_file = data_dir / filename
                if source_file.exists() and not target_file.exists():
                    shutil.copy2(source_file, target_file)
        environment = getattr(tenant, "environment", "test" if tenant.bot_id == "test_bot" else "production")
        # Test data/output stay isolated per bot.  The advisor test bot must
        # still read published properties from the real source so a real code
        # such as 58629 can be tested.  Sales test keeps its deterministic
        # mock flow unless an explicit per-bot test implementation is added.
        mock_data = os.getenv("BOT_MOCK_DATA", "")
        if environment == "test" and bot_type == "sales":
            mock_data = "1"
        elif bot_type == "advisor" and not LOCAL_MINIAPP_MOCKS:
            # Advisor test and production must both use the published source.
            # The sales test is the only profile that receives deterministic
            # mock inventory.
            mock_data = ""
        return {
            **os.environ,
            "BOT_RUNTIME_TOKEN": token,
            "BOT_RUNTIME_ID": tenant.bot_id,
            "BOT_DATA_DIR": str(data_dir),
            "BOT_CONFIG_PATH": str(config_path),
            "BOT_RUNTIME_EVENT_FILE": str(data_dir / "runtime_events.jsonl"),
            "BOT_LOCK_FILE": str(data_dir / "bot.lock"),
            "BOT_SHARE_CACHE_FILE": str(data_dir / "share_cache.json"),
            "BOT_SOURCE_CONFIG_FILE": str(source_path),
            "BOT_CACHE_CONTROL_FILE": str(data_dir / "cache_control.json"),
            "BOT_RESTART_FLAG": str(data_dir / "restart.flag"),
            # Web and worker must address the same private receipt root. The
            # old per-bot path remains readable for already stored receipts.
            "RECEIPT_STORAGE_DIR": str(receipt_dir),
            "IMAGES_DIR": str(data_dir / "downloaded_images"),
            "BOT_PROFILE": "sales" if bot_type == "sales" else "advisor",
            "BOT_ENVIRONMENT": runtime_environment(),
            "BOT_TENANT_ENVIRONMENT": environment,
            "BOT_MOCK_DATA": mock_data,
        }

    def _launch(self, tenant: Tenant, token: str):
        event_file = self.runtime_dir / tenant.bot_id / "runtime_events.jsonl"
        self.event_offsets[tenant.bot_id] = event_file.stat().st_size if event_file.exists() else 0
        child_env = self._prepare_env(tenant, token)
        diagnostics = (
            child_env.get("BOT_ENVIRONMENT") == "test"
            and os.getenv("ADVISOR24_LOCAL_WORKER_DIAGNOSTICS", "").strip().lower()
            in {"1", "true", "yes", "on"}
        )
        # Child output must remain observable under systemd/journald and must
        # not be allowed to block a poller on a full pipe.  The bounded drain
        # redacts secrets and omits handler/user lines that may contain private
        # message content.  The same safe path is used in local and production
        # environments; local mode additionally prints a diagnostic prefix.
        log_path = self.runtime_dir / tenant.bot_id / "worker-child.log"
        if diagnostics:
            try:
                (log_path.parent / "worker-launch-command.log").write_text(
                    f"executable={sys.executable}\nmodule=bot.main\nparent_pid={os.getpid()}\n",
                    encoding="utf-8",
                )
            except OSError:
                pass
        process = subprocess.Popen(
            [sys.executable, "-m", "bot.main"],
            cwd=str(self.base_dir),
            env=child_env,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
            bufsize=1,
        )
        thread = threading.Thread(
            target=self._drain_local_child_output,
            args=(tenant.bot_id, process, log_path, diagnostics),
            name=f"child-output-{tenant.bot_id}",
            daemon=True,
        )
        self._diagnostic_threads[tenant.bot_id] = thread
        thread.start()
        if diagnostics:
            record_log(
                category="runtime.local_diagnostics",
                bot_id=tenant.bot_id,
                message="bounded child diagnostics enabled",
            )
        return process

    def _drain_local_child_output(self, bot_id: str, process, log_path: Path, echo: bool = False) -> None:
        max_bytes = 64 * 1024
        max_lines = 400
        omitted_markers = ("[HANDLER]", "[USER]", "[MSG]", "[SEND]")
        written = 0
        lines = 0
        try:
            with log_path.open("w", encoding="utf-8") as stream:
                child_stream = process.stdout
                if child_stream is None:
                    return
                for raw_line in child_stream:
                    safe_line = redact_log_value(raw_line.rstrip("\r\n"), 1000)
                    if any(marker in safe_line for marker in omitted_markers):
                        continue
                    encoded_size = len((safe_line + "\n").encode("utf-8"))
                    if lines < max_lines and written + encoded_size <= max_bytes:
                        stream.write(safe_line + "\n")
                        stream.flush()
                        written += encoded_size
                        lines += 1
                        print(f"[LOCAL {bot_id}] {safe_line}" if echo else f"[BOT {bot_id}] {safe_line}", flush=True)
                    # Continue draining after the file cap; otherwise the
                    # child could block on a full stdout pipe.
        except (OSError, ValueError):
            return
        finally:
            self._diagnostic_threads.pop(bot_id, None)

    async def _stop_process(self, bot_id: str) -> None:
        process = self.processes.pop(bot_id, None)
        if process is None:
            return
        self.identity_processes = {key: value for key, value in self.identity_processes.items() if value != bot_id}
        if process.poll() is None:
            process.terminate()
            try:
                await asyncio.to_thread(process.wait, 10)
            except subprocess.TimeoutExpired:
                process.kill()
                await asyncio.to_thread(process.wait)
        diagnostic_thread = self._diagnostic_threads.get(bot_id)
        if diagnostic_thread is not None:
            await asyncio.to_thread(diagnostic_thread.join, 1)

    async def restore_desired_runtimes(self) -> dict[str, str]:
        """Recreate centrally managed runtimes requested before a worker restart.

        The database is the source of desired state; external and stopped
        tenants are deliberately ignored.  Identity and token checks happen
        before launch, and the in-memory identity registry prevents two rows
        with the same verified Bale bot from being started by this worker.
        """
        with session_scope() as db:
            rows = db.scalars(select(Tenant).order_by(Tenant.id)).all()
            snapshots = {
                row.bot_id: (row.execution_mode, config_of(row).get("desired_status"))
                for row in rows
            }
        outcomes: dict[str, str] = {}
        for bot_id, (execution_mode, desired_status) in snapshots.items():
            async with self._lock(bot_id):
                # The common case is a stopped/external tenant.  Its desired
                # state was already read in the inventory query above; avoid
                # reopening a second SQLAlchemy session just to return the
                # same deterministic outcome.  Running candidates are still
                # reloaded inside their own transaction before any mutation.
                if execution_mode == "external":
                    outcomes[bot_id] = "skipped_external"
                    continue
                if desired_status != "running":
                    outcomes[bot_id] = "skipped_not_requested"
                    continue
                with session_scope() as db:
                    tenant = db.scalar(select(Tenant).where(Tenant.bot_id == bot_id))
                    if tenant is None:
                        continue
                    config = config_of(tenant)
                    # A command may have changed the desired state after the
                    # inventory snapshot. Preserve the existing live check.
                    if tenant.execution_mode == "external":
                        outcomes[bot_id] = "skipped_external"
                        continue
                    if config.get("desired_status") != "running":
                        outcomes[bot_id] = "skipped_not_requested"
                        continue
                    current = self.processes.get(bot_id)
                    if current is not None and current.poll() is None:
                        outcomes[bot_id] = "already_owned"
                        continue
                    try:
                        check_bot_policy(bot_id, tenant.environment)
                    except RuntimeGuardError:
                        outcomes[bot_id] = "skipped_environment_policy"
                        continue
                    if time.monotonic() < self.restart_after.get(bot_id, 0):
                        outcomes[bot_id] = "backoff"
                        continue
                    subscription_error = _subscription_block_reason(db, tenant)
                    if subscription_error:
                        set_runtime(tenant, actual="error", error=subscription_error)
                        outcomes[bot_id] = "error_subscription"
                        continue
                    if not tenant.token_ciphertext:
                        set_runtime(tenant, actual="error", error="bot token is not registered")
                        outcomes[bot_id] = "error_missing_token"
                        continue
                    identity = db.scalar(select(BaleBotIdentity).where(BaleBotIdentity.tenant_id == tenant.id))
                    bale_bot_id = str(identity.bale_bot_id if identity else config.get("bale_bot_id", "")).strip()
                    if not identity or config.get("connection_status") != "verified":
                        set_runtime(tenant, actual="error", error="verified Bale identity is required")
                        outcomes[bot_id] = "error_unverified_identity"
                        continue
                    duplicate = db.scalar(
                        select(BaleBotIdentity).where(
                            BaleBotIdentity.bale_bot_id == bale_bot_id,
                            BaleBotIdentity.tenant_id != tenant.id,
                        )
                    )
                    if duplicate or (bale_bot_id in self.identity_processes and self.identity_processes[bale_bot_id] != bot_id):
                        set_runtime(tenant, actual="error", error="this Bale bot identity is already running")
                        outcomes[bot_id] = "error_duplicate_identity"
                        continue
                    try:
                        token = decrypt_token(tenant.token_ciphertext)
                        set_runtime(tenant, actual="starting", startup=now_iso())
                        process = self.launcher(tenant, token)
                    except Exception:
                        set_runtime(tenant, actual="error", error="runtime launch failed")
                        self._schedule_restart(bot_id)
                        outcomes[bot_id] = "error_launch"
                        continue
                    self.processes[bot_id] = process
                    self.identity_processes[bale_bot_id] = bot_id
                    value = config_of(tenant)
                    value["runtime_pid"] = getattr(process, "pid", None)
                    save_config(tenant, value)
                    outcomes[bot_id] = "started"
        return outcomes

    @staticmethod
    def _register_ready_notice(db, tenant: Tenant, was_previously_active: bool) -> bool:
        if tenant.bot_type != "advisor":
            return False
        lifecycle_key = f"advisor-ready:{tenant.id}"
        value = config_of(tenant)
        if not db.scalar(select(BotActivationNotice).where(
                BotActivationNotice.lifecycle_key == lifecycle_key)):
            if value.get("ready_notified_at"):
                status = "delivered"
            elif was_previously_active:
                status = "suppressed_legacy"
            else:
                status = "pending"
            insert_once(
                db,
                BotActivationNotice,
                {
                    "tenant_id": tenant.id,
                    "lifecycle_key": lifecycle_key,
                    "status": status,
                    "delivered_at": utcnow() if status == "delivered" else None,
                },
                ["lifecycle_key"],
            )
        notice = db.scalar(select(BotActivationNotice).where(
            BotActivationNotice.lifecycle_key == lifecycle_key))
        if not notice:
            return False
        if notice.status == "pending" and value.get("ready_notified_at"):
            notice.status = "delivered"
            notice.delivered_at = utcnow()
            notice.updated_at = utcnow()
            notice.error = "legacy_success_marker"
        return notice.status == "pending"

    async def _notify_ready(self, bot_id: str) -> None:
        if runtime_environment() != "production":
            return
        client = None
        notice_id = None
        target = ""
        text = ""
        token = ""
        pending_reason = None
        try:
            with session_scope() as db:
                tenant = db.scalar(select(Tenant).where(Tenant.bot_id == bot_id))
                if not tenant or tenant.bot_type != "advisor":
                    return
                check_bot_policy(tenant.bot_id, tenant.environment)
                notice = db.scalar(select(BotActivationNotice).where(
                    BotActivationNotice.tenant_id == tenant.id))
                if not notice or notice.status != "pending":
                    return
                if config_of(tenant).get("ready_notified_at"):
                    notice.status = "delivered"
                    notice.delivered_at = utcnow()
                    notice.updated_at = utcnow()
                    notice.error = "legacy_success_marker"
                    return

                if not notice.recipient_bale_user_id or not notice.payload_text:
                    subscription = db.scalar(select(Subscription).where(
                        Subscription.bot_id == bot_id,
                        Subscription.status == "active",
                    ).order_by(Subscription.id.desc()))
                    order = db.get(Order, subscription.order_id) if subscription and subscription.order_id else None
                    try:
                        snapshot = json.loads(order.snapshot_json or "{}") if order else {}
                    except (TypeError, json.JSONDecodeError):
                        snapshot = {}
                    user_id = str(snapshot.get("bale_user_id", "")).strip()
                    if not user_id:
                        pending_reason = "purchaser_identity_unavailable"
                    else:
                        identity = db.scalar(select(BaleBotIdentity).where(
                            BaleBotIdentity.tenant_id == tenant.id))
                        username = (identity.username or "").strip().lstrip("@") if identity else ""
                        bot_link = f"https://ble.ir/{username}" if username else "بات اختصاصی شما"
                        environment = str(getattr(tenant, "environment", "test") or "test")
                        ready_row = db.scalar(select(SalesMessage).where(
                            SalesMessage.environment == environment,
                            SalesMessage.message_key == "ready",
                        ))
                        text = ready_row.published_text if ready_row and ready_row.published_text else (
                            "✅ بات اختصاصی‌ات فعال شد.\n\n🔗 لینک بات: {bot_link}\n\n"
                            "روی لینک بزن و /start را بفرست.\n\nبرای تغییر نام، عکس یا توضیحات، "
                            "بات سازندهٔ بله را باز کن و گزینهٔ مربوط را بزن.\n"
                            "متن خوش‌آمدی /start از سرویس مشاور ۲۴ می‌آید."
                        )
                        try:
                            text = text.format_map({"bot_link": bot_link})
                        except (KeyError, ValueError):
                            text = f"✅ بات اختصاصی‌ات فعال شد.\n\n🔗 لینک بات: {bot_link}\n\nبرای شروع /start را بفرست."
                        notice.recipient_bale_user_id = user_id
                        notice.payload_text = text

                if pending_reason is None:
                    target = notice.recipient_bale_user_id
                    text = notice.payload_text
                    subscription = db.scalar(select(Subscription).where(
                        Subscription.bot_id == bot_id,
                        Subscription.status == "active",
                    ).order_by(Subscription.id.desc()))
                    order = db.get(Order, subscription.order_id) if subscription and subscription.order_id else None
                    environment = str(getattr(tenant, "environment", "test") or "test")
                    sales_bot_id = str(
                        order.bot_id if order and order.bot_id
                        else ("sales_bot" if environment == "production" else "test_sales_bot")
                    )
                    sales_tenant = db.scalar(select(Tenant).where(Tenant.bot_id == sales_bot_id))
                    token_sources = []
                    if sales_tenant and sales_tenant.token_ciphertext:
                        try:
                            check_bot_policy(sales_tenant.bot_id, sales_tenant.environment)
                        except RuntimeGuardError:
                            pass
                        else:
                            token_sources.append(sales_tenant.token_ciphertext)
                    if tenant.token_ciphertext and (
                        not sales_tenant or sales_tenant.bot_id != tenant.bot_id
                    ):
                        token_sources.append(tenant.token_ciphertext)
                    for ciphertext in token_sources:
                        try:
                            token = decrypt_token(ciphertext)
                            break
                        except Exception:
                            continue
                    if not token:
                        notice.error = "activation_token_unavailable"
                        pending_reason = "sender_token_unavailable"

                if pending_reason is None:
                    claim = db.execute(
                        update(BotActivationNotice)
                        .where(
                            BotActivationNotice.id == notice.id,
                            BotActivationNotice.status == "pending",
                        )
                        .values(
                            status="sending",
                            attempts=BotActivationNotice.attempts + 1,
                            error=None,
                            updated_at=utcnow(),
                        )
                    )
                    if claim.rowcount == 1:
                        notice_id = notice.id
        except Exception as exc:
            record_log(
                level="ERROR", category="activation.notification",
                bot_id=bot_id,
                message=f"activation notice preparation failed: {type(exc).__name__}",
            )
            return

        if pending_reason:
            record_log(
                level="WARNING", category="activation.notification",
                bot_id=bot_id,
                message=f"activation notice remains pending: {pending_reason}",
            )
            return
        if notice_id is None:
            return

        try:
            client = default_client_factory(token)
        except Exception as exc:
            with session_scope() as db:
                notice = db.get(BotActivationNotice, notice_id)
                if notice and notice.status == "sending":
                    notice.status = "pending"
                    notice.error = f"sender_client_unavailable:{type(exc).__name__}"
                    notice.updated_at = utcnow()
            record_log(
                level="ERROR", category="activation.notification",
                bot_id=bot_id,
                message=f"activation sender client unavailable: {type(exc).__name__}",
            )
            return

        try:
            await client.send_message(target, text)
        except asyncio.CancelledError:
            with session_scope() as db:
                notice = db.get(BotActivationNotice, notice_id)
                if notice and notice.status == "sending":
                    notice.status = "uncertain"
                    notice.error = "delivery_cancelled_outcome_unknown"
                    notice.updated_at = utcnow()
            raise
        except Exception as exc:
            with session_scope() as db:
                notice = db.get(BotActivationNotice, notice_id)
                if notice and notice.status == "sending":
                    notice.status = "uncertain"
                    notice.error = f"delivery_outcome_unknown:{type(exc).__name__}"
                    notice.updated_at = utcnow()
            record_log(
                level="ERROR", category="activation.notification",
                bot_id=bot_id,
                message="activation notice delivery outcome is uncertain; automatic resend suppressed",
            )
            return
        else:
            with session_scope() as db:
                notice = db.get(BotActivationNotice, notice_id)
                tenant = db.scalar(select(Tenant).where(Tenant.bot_id == bot_id))
                if notice and notice.status == "sending":
                    notice.status = "delivered"
                    notice.delivered_at = utcnow()
                    notice.updated_at = utcnow()
                    notice.error = None
                if tenant:
                    value = config_of(tenant)
                    value["ready_notified_at"] = now_iso()
                    save_config(tenant, value)
            record_log(
                level="INFO", category="activation.notification",
                bot_id=bot_id, message="activation notice delivered",
            )
        finally:
            if client is not None:
                try:
                    await client.aclose()
                except Exception:
                    record_log(
                        level="WARNING", category="activation.notification",
                        bot_id=bot_id, message="activation sender client close failed",
                    )

    async def execute(self, command: RuntimeCommand) -> None:
        async with self._lock(command.bot_id):
            record_log(level="INFO", category="runtime.command", bot_id=command.bot_id, message=f"runtime command received: {command.command}", correlation_id=command.command_id)
            with session_scope() as db:
                tenant = db.scalar(select(Tenant).where(Tenant.bot_id == command.bot_id))
                if tenant is None:
                    command.status = "error"
                    command.error = "بات پیدا نشد"
                    command.completed_at = datetime.now(timezone.utc)
                    return
                value = config_of(tenant)
                try:
                    check_bot_policy(command.bot_id, tenant.environment)
                except RuntimeGuardError as exc:
                    command.status = "error"
                    command.error = str(exc)
                    command.completed_at = utcnow()
                    return
                if tenant.execution_mode == "external":
                    command.status = "error"
                    command.error = "external runtime is not centrally controlled"
                    command.completed_at = datetime.now(timezone.utc)
                    record_log(level="WARNING", category="runtime.command", bot_id=command.bot_id, message="central runtime command rejected for external bot", correlation_id=command.command_id)
                    return
                identity = str(value.get("bale_bot_id", "")).strip()
                if command.command == "stop":
                    record_log(level="INFO", category="runtime.stop", bot_id=command.bot_id, message="bot stop requested", correlation_id=command.command_id)
                    set_runtime(tenant, desired="stopped", actual="stopped")
                    await self._stop_process(command.bot_id)
                elif command.command in {"start", "restart"}:
                    verified = db.scalar(select(BaleBotIdentity).where(BaleBotIdentity.tenant_id == tenant.id))
                    if verified is None or value.get("connection_status") != "verified":
                        command.status = "error"
                        command.error = "verified Bale identity is required"
                        command.completed_at = utcnow()
                        return
                    identity = str(verified.bale_bot_id)
                    if command.command == "restart":
                        set_runtime(tenant, desired="running", actual="starting", startup=now_iso())
                        await self._stop_process(command.bot_id)
                    elif command.bot_id in self.processes and self.processes[command.bot_id].poll() is None:
                        set_runtime(tenant, desired="running", actual="running")
                    if command.bot_id not in self.processes:
                        subscription_error = _subscription_block_reason(db, tenant)
                        if subscription_error:
                            set_runtime(tenant, desired="error", actual="error", error=subscription_error)
                            command.status = "error"
                            command.error = subscription_error
                        elif not tenant.token_ciphertext:
                            set_runtime(tenant, desired="error", actual="error", error="توکن ثبت نشده است")
                            command.status = "error"
                            command.error = "توکن ثبت نشده است"
                        elif identity and (identity in self.identity_processes and self.identity_processes[identity] != command.bot_id or db.scalar(select(BaleBotIdentity).where(BaleBotIdentity.bale_bot_id == identity, BaleBotIdentity.tenant_id != tenant.id))):
                            set_runtime(tenant, desired="error", actual="error", error="این شناسهٔ بات در حال اجراست")
                            command.status = "error"
                            command.error = "این شناسهٔ بات در حال اجراست"
                        else:
                            token = decrypt_token(tenant.token_ciphertext)
                            set_runtime(tenant, desired="running", actual="starting", startup=now_iso())
                            process = self.launcher(tenant, token)
                            self.processes[command.bot_id] = process
                            if identity:
                                self.identity_processes[identity] = command.bot_id
                            value = config_of(tenant)
                            value["runtime_pid"] = getattr(process, "pid", None)
                            save_config(tenant, value)
                            record_log(level="INFO", category="runtime.start", bot_id=command.bot_id, message="bot process launched", correlation_id=command.command_id)
                else:
                    command.status = "error"
                    command.error = "فرمان نامعتبر است"
                command.status = "done" if command.status in {"queued", "processing"} else command.status
                command.completed_at = datetime.now(timezone.utc)

    async def process_queued(self) -> int:
        with session_scope() as db:
            eligible = self._eligible_bot_ids_in_session(db)
            commands = db.scalars(select(RuntimeCommand).where(
                RuntimeCommand.status == "queued",
                RuntimeCommand.bot_id.in_(eligible),
            ).order_by(RuntimeCommand.requested_at)).all()
            for item in commands:
                item.status = "processing"
        for command_id in [item.command_id for item in commands]:
            with session_scope() as db:
                command = db.scalar(select(RuntimeCommand).where(RuntimeCommand.command_id == command_id))
            if command:
                try:
                    # Do not hold the queue-reading SQLAlchemy session while
                    # execute() opens its own transaction. On SQLite this
                    # otherwise leaves a read lock and makes worker commands
                    # fail with a generic database error.
                    await self.execute(command)
                    status = command.status
                    error = command.error
                    completed_at = command.completed_at
                except Exception:
                    record_log(level="ERROR", category="runtime.command", bot_id=command.bot_id, message="runtime command execution failed", correlation_id=command_id)
                    status = "error"
                    error = "اجرای فرمان با خطا روبه‌رو شد"
                    completed_at = datetime.now(timezone.utc)
                with session_scope() as update_db:
                    persisted = update_db.scalar(select(RuntimeCommand).where(RuntimeCommand.command_id == command_id))
                    if persisted:
                        persisted.status = status
                        persisted.error = error
                        persisted.completed_at = completed_at
        await self.refresh_runtime()
        return len(commands)

    async def refresh_runtime(self) -> None:
        for bot_id, process in list(self.processes.items()):
            event_file = self.runtime_dir / bot_id / "runtime_events.jsonl"
            if event_file.exists():
                offset = self.event_offsets.get(bot_id, 0)
                with event_file.open("r", encoding="utf-8") as handle:
                    handle.seek(offset)
                    lines = handle.readlines()
                    self.event_offsets[bot_id] = handle.tell()
                for line in lines:
                    try:
                        payload = json.loads(line)
                        event = payload.get("event")
                    except json.JSONDecodeError:
                        continue
                    notify_ready = False
                    with session_scope() as db:
                        tenant = db.scalar(select(Tenant).where(Tenant.bot_id == bot_id))
                        if not tenant:
                            continue
                        if event == "started":
                            record_log(level="INFO", category="runtime.start", bot_id=bot_id, message="bot process started")
                            value = config_of(tenant)
                            version = str(payload.get("message") or "").strip()
                            value["runtime_version"] = version or "unknown"
                            save_config(tenant, value)
                        elif event == "connected":
                            record_log(level="INFO", category="bale.connection", bot_id=bot_id, message="Bale connection verified")
                            value = config_of(tenant)
                            value["last_successful_connection_at"] = now_iso()
                            save_config(tenant, value)
                        elif event == "polling_active":
                            record_log(level="INFO", category="runtime.polling", bot_id=bot_id, message="polling became active")
                            previous_config = config_of(tenant)
                            was_previously_active = bool(previous_config.get("last_successful_poll_at"))
                            set_runtime(tenant, desired="running", actual="running", poll=now_iso())
                            notify_ready = self._register_ready_notice(
                                db, tenant, was_previously_active,
                            )
                        elif event == "error":
                            record_log(level="ERROR", category="bale.connection", bot_id=bot_id, message="Bale polling or connection error")
                            set_runtime(tenant, actual="error", error="ارتباط با بله یا polling ناموفق بود")
                    if notify_ready:
                        await self._notify_ready(bot_id)
            if process.poll() is not None:
                self.processes.pop(bot_id, None)
                self.identity_processes = {key: value for key, value in self.identity_processes.items() if value != bot_id}
                self._schedule_restart(bot_id)
                with session_scope() as db:
                    tenant = db.scalar(select(Tenant).where(Tenant.bot_id == bot_id))
                    if tenant:
                        value = config_of(tenant)
                        desired = value.get("desired_status", "stopped")
                        record_log(level="WARNING" if desired == "stopped" else "ERROR", category="runtime.stop" if desired == "stopped" else "runtime.crash", bot_id=bot_id, message="bot process stopped" if desired == "stopped" else "bot process exited unexpectedly")
                        set_runtime(tenant, actual="stopped" if desired == "stopped" else "error", error=None if desired == "stopped" else "پردازش بات متوقف شد")

    def _schedule_restart(self, bot_id: str) -> None:
        failures = self.restart_failures.get(bot_id, 0) + 1
        self.restart_failures[bot_id] = failures
        self.restart_after[bot_id] = time.monotonic() + min(60, 2 ** min(failures, 6))

    async def shutdown(self) -> None:
        # Keep desired state intact so the next owner can restore it.
        await asyncio.gather(*(self._stop_process(bot_id) for bot_id in list(self.processes)))

    async def run_forever(self, interval: float = 0.5, *, ownership=None) -> None:
        if ownership is None:
            raise RuntimeGuardError("supervisor lifetime ownership is required")
        environment = runtime_environment()
        tasks: dict[str, asyncio.Task] = {}
        last_run: dict[str, float] = {}

        async def refresh_links(bot_ids: set[str]) -> None:
            await asyncio.to_thread(refresh_pending_search_links, 2, bot_ids=bot_ids)

        async def background(name, factory):
            try:
                await factory()
            except asyncio.CancelledError:
                raise
            except Exception:
                record_log(level="ERROR", category="runtime.background", message=f"{name} task failed")

        try:
            while True:
                if ownership is not None:
                    ownership.assert_owned()
                await self.process_queued()
                await self.restore_desired_runtimes()
                now = asyncio.get_running_loop().time()
                if now - last_run.get("cleanup", 0) >= 60:
                    cleanup_expired_property_cache()
                    last_run["cleanup"] = now
                # Scope is passed even when empty, before dispatcher claims,
                # recovery or attempts. Staging/test never dispatch here.
                if environment == "production":
                    due: list[tuple[str, object]] = []
                    for name, period, factory in (
                        ("links", 1, lambda scope: refresh_links(scope)),
                        ("reporter", 30, lambda scope: retry_failed_reports(bot_ids=scope)),
                        ("publishing", 1, lambda scope: process_due_jobs(limit=4, bot_ids=scope)),
                    ):
                        task = tasks.get(name)
                        if now - last_run.get(name, 0) >= period and (task is None or task.done()):
                            due.append((name, factory))
                            last_run[name] = now
                    if due:
                        # All dispatchers in one scheduler cycle receive one
                        # consistent policy snapshot instead of each opening
                        # and scanning the tenant table independently.
                        scope = await asyncio.to_thread(self.eligible_bot_ids)
                        for name, factory in due:
                            tasks[name] = asyncio.create_task(
                                background(name, lambda factory=factory, scope=scope: factory(scope))
                            )
                await asyncio.sleep(interval)
        finally:
            for task in tasks.values():
                task.cancel()
            await asyncio.gather(*tasks.values(), return_exceptions=True)
            await self.shutdown()



def create_command(bot_id: str, command: str, requested_by: int | None = None) -> str:
    command_id = uuid.uuid4().hex
    with session_scope() as db:
        db.add(RuntimeCommand(command_id=command_id, bot_id=bot_id, command=command, requested_by=requested_by))
    return command_id


class PollingRegistry:
    """Small injectable registry used by the worker and deterministic tests."""

    def __init__(self, launcher):
        self.launcher = launcher
        self.active: dict[str, object] = {}
        self.locks: dict[str, asyncio.Lock] = {}

    async def apply(self, bale_bot_id: str, command: str):
        lock = self.locks.setdefault(bale_bot_id, asyncio.Lock())
        async with lock:
            process = self.active.get(bale_bot_id)
            if command == "stop":
                if process is not None:
                    await process.stop()
                self.active.pop(bale_bot_id, None)
                return "stopped"
            if command == "restart" and process is not None:
                await process.stop()
                self.active.pop(bale_bot_id, None)
            if bale_bot_id not in self.active:
                self.active[bale_bot_id] = await self.launcher(bale_bot_id)
            return "running"
