import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from core.bale import BotVerification, verify_token
from core.runtime import PollingRegistry


class FakeClient:
    get_updates_calls = 0

    async def get_me(self):
        return type("User", (), {"id": 7001, "username": "test_bot", "first_name": "Test", "last_name": ""})()

    async def get_updates(self, **_):
        self.get_updates_calls += 1
        raise AssertionError("connection check must not start polling")

    async def aclose(self):
        return None


def fake_factory(_token):
    return FakeClient()


class FakeProcess:
    def __init__(self, bot_id, calls):
        self.bot_id = bot_id
        self.calls = calls
        self.stopped = False

    async def stop(self):
        self.stopped = True
        self.calls.append(("stop", self.bot_id))


async def main():
    result = await verify_token("fake-token", client_factory=fake_factory)
    assert result.ok and result.code == "verified" and result.bale_bot_id == "7001" and result.username == "test_bot"
    assert FakeClient.get_updates_calls == 0

    calls = []
    async def launch(bot_id):
        calls.append(("start", bot_id))
        return FakeProcess(bot_id, calls)

    registry = PollingRegistry(launch)
    await asyncio.gather(*(registry.apply("7001", "start") for _ in range(3)))
    assert calls.count(("start", "7001")) == 1
    await registry.apply("7001", "restart")
    assert calls == [("start", "7001"), ("stop", "7001"), ("start", "7001")]
    await registry.apply("7001", "stop")
    assert len(registry.active) == 0
    print("RUNTIME_WORKER_SMOKE: PASS")


if __name__ == "__main__":
    asyncio.run(main())
