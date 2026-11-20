from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable

from baleRobot import APIError, AsyncBaleClient, BaleError, NetworkError, ServerError


@dataclass(frozen=True)
class BotVerification:
    ok: bool
    code: str
    message: str
    bale_bot_id: str = ""
    username: str = ""
    display_name: str = ""


ClientFactory = Callable[[str], Any]


def default_client_factory(token: str) -> AsyncBaleClient:
    return AsyncBaleClient(token, timeout=15, connect_timeout=8, auto_retry=False, max_retries=0)


async def verify_token(token: str, client_factory: ClientFactory = default_client_factory, *, require_bot: bool = False) -> BotVerification:
    client = None
    try:
        client = client_factory(token)
        user = await client.get_me()
        if require_bot and (not getattr(user, "is_bot", False) or not str(user.id).isdigit()):
            return BotVerification(False, "invalid_token", "هویت دریافت‌شده متعلق به بات معتبر نیست.")
        return BotVerification(
            ok=True,
            code="verified",
            message="اتصال با موفقیت تأیید شد.",
            bale_bot_id=str(user.id),
            username=(user.username or "").strip(),
            display_name=" ".join(part for part in (user.first_name or "", user.last_name or "") if part).strip(),
        )
    except NetworkError:
        return BotVerification(False, "network_error", "ارتباط با سرویس بله برقرار نشد. دوباره تلاش کنید.")
    except ServerError:
        return BotVerification(False, "bale_unavailable", "سرویس بله موقتاً در دسترس نیست. دوباره تلاش کنید.")
    except APIError:
        return BotVerification(False, "invalid_token", "توکن نامعتبر است یا بله آن را نپذیرفت.")
    except BaleError:
        return BotVerification(False, "bale_error", "بررسی توکن در بله ناموفق بود.")
    except Exception:
        return BotVerification(False, "network_error", "بررسی اتصال انجام نشد. دوباره تلاش کنید.")
    finally:
        if client is not None:
            try:
                await client.aclose()
            except Exception:
                pass
