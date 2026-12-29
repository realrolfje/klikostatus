"""Data update coordinator for the Kliko Container Manager integration."""

from __future__ import annotations

from datetime import timedelta
import logging
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_PASSWORD
from homeassistant.core import HomeAssistant
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .api import KlikoApiClient, KlikoApiError, SpaarnelandenApiClient
from .const import (
    CLIENTS,
    CONF_APP,
    CONF_CARD_NUMBER,
    CONF_CLIENT,
    CONF_CLIENT_NAME,
    CONF_CONTAINER_NUMBER,
    CONF_CONTAINER_NUMBERS,
    CONF_CONTAINERS_URL,
    CONF_LOGIN_TYPE,
    CONF_LOGIN_URL,
    CONF_SCAN_INTERVAL_MINUTES,
    CONF_SOURCE,
    CONF_STREET_NUMBER,
    CONF_STREET_NUMBER_ADDITION,
    CONF_ZIP_CODE,
    CONF_LOW_TICKS_THRESHOLD,
    DEFAULT_LOW_TICKS_THRESHOLD,
    DEFAULT_SCAN_INTERVAL_MINUTES,
    DOMAIN,
    LOGIN_TYPE_ADDRESS,
    LOGIN_TYPE_ADDRESS_AND_CARDNUMBER,
    SOURCE_KLIKO_MANAGER,
    SOURCE_SPAARNELANDEN,
)

_LOGGER = logging.getLogger(__name__)


def _derive_client_settings(data: dict[str, Any]) -> dict[str, str]:
    """Return endpoint settings derived from the configured Kliko client."""
    client_id = data[CONF_CLIENT]
    login_type = data.get(CONF_LOGIN_TYPE, CLIENTS[client_id]["login_type"])
    source = data.get(
        CONF_SOURCE,
        CLIENTS[client_id].get(CONF_SOURCE, SOURCE_KLIKO_MANAGER),
    )
    if source == SOURCE_SPAARNELANDEN:
        return {
            CONF_CONTAINERS_URL: data.get(
                CONF_CONTAINERS_URL,
                CLIENTS[client_id]["containers_url"],
            ),
            CONF_LOGIN_TYPE: login_type,
            CONF_SOURCE: source,
        }

    login_endpoint = (
        "loginWithAddress"
        if login_type in (LOGIN_TYPE_ADDRESS, LOGIN_TYPE_ADDRESS_AND_CARDNUMBER)
        else "loginWithPassword"
    )
    return {
        CONF_APP: data.get(CONF_APP, f"cp-{client_id}.kcm.com"),
        CONF_CLIENT_NAME: data.get(CONF_CLIENT_NAME, client_id),
        CONF_CONTAINERS_URL: data.get(
            CONF_CONTAINERS_URL,
            f"https://cp-{client_id}.klikocontainermanager.com/MyKliko/getMyContainers",
        ),
        CONF_LOGIN_TYPE: login_type,
        CONF_SOURCE: source,
        CONF_LOGIN_URL: data.get(
            CONF_LOGIN_URL,
            f"https://cp-{client_id}.klikocontainermanager.com/MyKliko/{login_endpoint}",
        ),
    }


class KlikoDataUpdateCoordinator(DataUpdateCoordinator[dict[str, dict[str, Any]]]):
    """Coordinator that fetches Kliko container state."""

    config_entry: ConfigEntry
    supports_ticks = False
    ticks: int | None = None

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry) -> None:
        """Initialize the coordinator."""
        super().__init__(
            hass,
            logger=_LOGGER,
            name=DOMAIN,
            update_interval=timedelta(
                minutes=entry.options.get(
                    CONF_SCAN_INTERVAL_MINUTES,
                    entry.data.get(
                        CONF_SCAN_INTERVAL_MINUTES,
                        DEFAULT_SCAN_INTERVAL_MINUTES,
                    ),
                )
            ),
        )
        self.config_entry = entry
        self.container_numbers = _configured_container_numbers(
            {**entry.data, **entry.options}
        )
        client_settings = _derive_client_settings(entry.data)
        session = async_get_clientsession(hass)
        if client_settings[CONF_SOURCE] == SOURCE_SPAARNELANDEN:
            self.client = SpaarnelandenApiClient(
                session,
                client_settings[CONF_CONTAINERS_URL],
            )
        else:
            self.client = KlikoApiClient(
                session,
                client_settings[CONF_LOGIN_URL],
                client_settings[CONF_CONTAINERS_URL],
                client_settings[CONF_LOGIN_TYPE],
                client_settings[CONF_CLIENT_NAME],
                client_settings[CONF_APP],
                entry.data.get(CONF_CARD_NUMBER),
                entry.data.get(CONF_PASSWORD),
                entry.data.get(CONF_ZIP_CODE),
                entry.data.get(CONF_STREET_NUMBER),
                entry.data.get(CONF_STREET_NUMBER_ADDITION),
            )

    async def _async_update_data(self) -> dict[str, dict[str, Any]]:
        """Fetch the latest container data for all selected containers."""
        try:
            containers = await self.client.async_get_containers()
        except KlikoApiError as err:
            raise UpdateFailed(str(err)) from err

        selected = {
            container_number.strip().casefold(): container_number
            for container_number in self.container_numbers
        }
        data: dict[str, dict[str, Any]] = {}
        for container in containers:
            container_number = str(container.get("containerNumber", "")).strip()
            configured_number = selected.get(container_number.casefold())
            if configured_number is not None:
                data[configured_number] = container

        missing = [
            container_number
            for container_number in self.container_numbers
            if container_number not in data
        ]
        if missing:
            raise UpdateFailed(
                f"Configured Kliko containers were not found: {', '.join(missing)}"
            )

        self.ticks = None
        if isinstance(self.client, KlikoApiClient) and self.client.supports_ticks:
            self.supports_ticks = True
            try:
                self.ticks = await self.client.async_get_ticks()
            except KlikoApiError as err:
                _LOGGER.debug("Could not update Kliko balance: %s", err)
        _update_balance_issue(self.hass, self.config_entry, self.ticks)
        return data


def _update_balance_issue(hass: HomeAssistant, entry: ConfigEntry, ticks: int | None) -> None:
    """Keep the last warning during temporary balance outages."""
    threshold = entry.options.get(CONF_LOW_TICKS_THRESHOLD, DEFAULT_LOW_TICKS_THRESHOLD)
    issue_id = f"low_ticks_{entry.entry_id}"
    if threshold == 0 or (ticks is not None and ticks >= threshold):
        ir.async_delete_issue(hass, DOMAIN, issue_id)
    elif ticks is not None:
        ir.async_create_issue(
            hass,
            DOMAIN,
            issue_id,
            config_entry_id=entry.entry_id,
            is_fixable=False,
            severity=ir.IssueSeverity.WARNING,
            translation_key="low_ticks",
            translation_placeholders={
                "name": entry.title,
                "ticks": str(ticks),
                "threshold": str(threshold),
            },
        )


def _configured_container_numbers(data: dict[str, Any]) -> list[str]:
    """Return configured container numbers, including legacy single-container data."""
    container_numbers = data.get(CONF_CONTAINER_NUMBERS)
    if isinstance(container_numbers, list):
        return [str(container_number) for container_number in container_numbers]

    container_number = data.get(CONF_CONTAINER_NUMBER)
    if container_number is None:
        return []
    return [str(container_number)]
