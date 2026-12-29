"""Verify low balance warnings with the Home Assistant issue registry."""

from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, patch

import voluptuous as vol
from homeassistant.core import HomeAssistant
from homeassistant.helpers import issue_registry as ir

from custom_components.kliko_status.config_flow import KlikoOptionsFlow
from custom_components.kliko_status.const import CONF_LOW_TICKS_THRESHOLD, DOMAIN
from custom_components.kliko_status.coordinator import _update_balance_issue


class RepairTests(IsolatedAsyncioTestCase):
    async def test_threshold(self):
        hass = HomeAssistant(self.enterContext(TemporaryDirectory()))
        hass.config_entries = SimpleNamespace(async_get_entry=lambda _: SimpleNamespace(domain=DOMAIN))
        await ir.async_load(hass)
        registry = ir.async_get(hass)
        entry = SimpleNamespace(entry_id="test", options={}, title="Test")

        def check(ticks, expected):
            _update_balance_issue(hass, entry, ticks)
            issue = registry.async_get_issue(DOMAIN, "low_ticks_test")
            self.assertEqual(issue is not None, expected)
            if expected and ticks is not None:
                self.assertEqual(issue.translation_placeholders["ticks"], str(ticks))

        check(5, False)
        check(4, True)
        check(None, True)
        check(0, True)
        check(5, False)
        entry.options[CONF_LOW_TICKS_THRESHOLD] = 15
        check(13, True)
        entry.options[CONF_LOW_TICKS_THRESHOLD] = 0
        check(None, False)
        check(0, False)
        await hass.async_block_till_done()

    async def test_options(self):
        coordinator = SimpleNamespace(supports_ticks=True)
        entry = SimpleNamespace(
            options={}, data={"container_numbers": ["1"]},
            runtime_data=SimpleNamespace(coordinator=coordinator),
        )
        flow = SimpleNamespace(config_entry=entry, hass=None)
        with patch("custom_components.kliko_status.config_flow.async_fetch_containers",
                   new=AsyncMock(return_value=[{"containerNumber": "1"}])):
            schema, _ = await KlikoOptionsFlow._async_options_schema(flow)
            self.assertEqual(schema({})[CONF_LOW_TICKS_THRESHOLD], 5)
            self.assertEqual(schema({CONF_LOW_TICKS_THRESHOLD: 0})[CONF_LOW_TICKS_THRESHOLD], 0)
            with self.assertRaises(vol.Invalid):
                schema({CONF_LOW_TICKS_THRESHOLD: -1})
            coordinator.supports_ticks = False
            schema, _ = await KlikoOptionsFlow._async_options_schema(flow)
            self.assertNotIn(CONF_LOW_TICKS_THRESHOLD, schema.schema)
