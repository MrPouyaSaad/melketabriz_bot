from __future__ import annotations

import asyncio
import json
import os
import sys
import tempfile
import time
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from core.runtime import PollingRegistry, RuntimeSupervisor


class FakeProcess:
    async def stop(self):
        return None


async def main():
    os.environ.setdefault("BOT_RUNTIME_ALLOWED_IDS", "sales_bot,consultant_a,consultant_b,tenant_001")
    with tempfile.TemporaryDirectory() as folder:
        base = Path(folder)
        (base / "config.json").write_text(json.dumps({"admins": [{"chat_id": 111, "name": "legacy"}], "texts": {}}), encoding="utf-8")
        for name in ("users.jsonl", "messages.jsonl", "leads.jsonl"):
            (base / name).write_text(name + "\n", encoding="utf-8")
        supervisor = RuntimeSupervisor(base_dir=base)

        sales = SimpleNamespace(bot_id="sales_bot", display_name="Sales", environment="test", token_ciphertext=None, config_json=json.dumps({"bot_type": "sales"}))
        consultant_a = SimpleNamespace(bot_id="consultant_a", display_name="Advisor A", environment="test", token_ciphertext=None, config_json=json.dumps({"bot_type": "consultant", "bale_owner_id": "222"}))
        consultant_b = SimpleNamespace(bot_id="consultant_b", display_name="Advisor B", environment="test", token_ciphertext=None, config_json=json.dumps({"bot_type": "consultant", "bale_owner_id": "333"}))
        tenant = SimpleNamespace(bot_id="tenant_001", display_name="Collection", environment="test", token_ciphertext=None, config_json=json.dumps({"bot_type": "collection"}))

        sales_env = supervisor._prepare_env(sales, "fake")
        a_env = supervisor._prepare_env(consultant_a, "fake")
        b_env = supervisor._prepare_env(consultant_b, "fake")
        tenant_env = supervisor._prepare_env(tenant, "fake")
        sales_cfg = json.loads(Path(sales_env["BOT_CONFIG_PATH"]).read_text(encoding="utf-8"))
        a_cfg = json.loads(Path(a_env["BOT_CONFIG_PATH"]).read_text(encoding="utf-8"))
        b_cfg = json.loads(Path(b_env["BOT_CONFIG_PATH"]).read_text(encoding="utf-8"))
        assert sales_cfg["main_menu"][0]["action"] == "menu_sale"
        assert a_cfg["admins"][0]["chat_id"] == 222 and b_cfg["admins"][0]["chat_id"] == 333
        assert Path(tenant_env["BOT_DATA_DIR"], "users.jsonl").exists()
        assert sales_env["BOT_DATA_DIR"] != a_env["BOT_DATA_DIR"] != b_env["BOT_DATA_DIR"]
        assert sales_env["IMAGES_DIR"] != a_env["IMAGES_DIR"] != b_env["IMAGES_DIR"]

    os.environ["BOT_MOCK_DATA"] = "1"
    from bot.api_client import fetch_properties
    from bot import config_loader
    from bot.flows.start import handle_start
    from bot.send import set_client
    from types import SimpleNamespace as NS

    sent = []
    class FakeBaleClient:
        async def send_message(self, chat_id, text, **kwargs):
            sent.append((chat_id, text, kwargs.get("reply_markup")))
    set_client(FakeBaleClient())
    config_loader.MAIN_MENU_CFG = sales_cfg["main_menu"]
    start_t0 = time.perf_counter()
    await handle_start(NS(from_user=NS(id=401, first_name="Customer"), chat_id=401))
    await handle_start(NS(from_user=NS(id=402, first_name="Owner"), chat_id=402))
    start_ms = (time.perf_counter() - start_t0) * 1000
    assert [item[0] for item in sent[-2:]] == [401, 402]
    assert fetch_properties({})["list"] and fetch_properties({})["list"][0]["code"] == "TEST-1001"
    search_t0 = time.perf_counter()
    assert fetch_properties({})["list"]
    search_ms = (time.perf_counter() - search_t0) * 1000
    os.environ["BOT_PROFILE"] = "sales"
    from bot.handler import handle_update
    sent.clear()
    await handle_update(NS(message=NS(text="/start", chat_id=501, from_user=NS(id=501, first_name="Buyer")), callback_query=None))
    assert str(sent[-1][0]) == "501" and "مهندس احمدی" not in sent[-1][1]

    async def launch(_):
        return FakeProcess()
    registry = PollingRegistry(launch)
    started = time.perf_counter()
    await asyncio.gather(registry.apply("sales-id", "start"), registry.apply("sales-id", "start"))
    command_to_active_ms = (time.perf_counter() - started) * 1000
    assert len(registry.active) == 1
    print(f"BOT_PROFILE_SMOKE: PASS command_to_active_ms={command_to_active_ms:.2f} start_ms={start_ms:.2f} first_search_ms={search_ms:.2f}")


if __name__ == "__main__":
    asyncio.run(main())
