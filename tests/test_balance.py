"""Balance tests for a Home Assistant Python environment."""

from types import SimpleNamespace
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, patch

from custom_components.kliko_status.api import KlikoApiClient, KlikoApiError
from custom_components.kliko_status.coordinator import KlikoDataUpdateCoordinator
from custom_components.kliko_status.sensor import KlikoBalanceSensor, async_setup_entry


class BalanceTests(IsolatedAsyncioTestCase):
    def setUp(self):
        self.enterContext(patch("custom_components.kliko_status.coordinator.ir"))

    async def refresh(self, notation, *balances):
        client = KlikoApiClient(
            None, "login", "https://example.org/MyKliko/getMyContainers",
            "PASSWORD", "test", "test.app",
        )
        self.containers = [{"containerNumber": n} for n in ("1", "2")]
        responses = [
            {"success": True, "token": "test", "config": {"balanceNotation": notation}},
            self.containers,
        ]
        for balance in balances:
            responses.extend([balance, self.containers])
        client._async_post_json = AsyncMock(side_effect=responses)
        self.coordinator = SimpleNamespace(
            client=client, container_numbers=["1", "2"], supports_ticks=False,
            last_update_success=True,
            hass=None, config_entry=SimpleNamespace(options={}, entry_id="test", title="Test"),
        )
        await self.update()
        entry = SimpleNamespace(
            runtime_data=SimpleNamespace(coordinator=self.coordinator),
            entry_id="test", data={"client": "ouderamstel"}, options={},
        )
        entities = []
        await async_setup_entry(None, entry, entities.extend)
        return [e for e in entities if isinstance(e, KlikoBalanceSensor)]

    async def update(self):
        c = self.coordinator
        c.data = await KlikoDataUpdateCoordinator._async_update_data(c)
        self.assertEqual(list(c.data.values()), self.containers)

    async def test_shared_balance(self):
        sensor, = await self.refresh(
            {"NLPostfix": "tik(ken)"}, {"balance": "13.00"},
            KlikoApiError(), {"balance": "0.00"},
        )
        self.coordinator.client._async_post_json.assert_awaited_with(
            "https://example.org/MyKliko/getMyBalance", {"app": "test.app", "token": "test"}
        )
        self.assertEqual(sensor.native_value, 13)
        await self.update()
        self.assertFalse(sensor.available)
        await self.update()
        self.assertTrue(sensor.available)
        self.assertEqual(sensor.native_value, 0)

    async def test_invalid_balance(self):
        sensor, = await self.refresh({"ENPostfix": "tick(s)"}, {}, {"balance": "1.50"})
        self.assertFalse(sensor.available)
        await self.update()
        self.assertFalse(sensor.available)

    async def test_no_ticks(self):
        self.assertEqual(await self.refresh({"NLPrefix": "€"}), [])
        self.assertEqual(self.coordinator.client._async_post_json.await_count, 2)
