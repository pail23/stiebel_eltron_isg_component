"""Polling of the ISG web interface.

Ported from pmq/stiebel-eltron-http (fork MiJo112). The web interface is read
next to Modbus for the values Modbus does not offer, and alone on ISGs
without Modbus.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import timedelta
import logging
from typing import Any

import aiohttp
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_HOST, CONF_PASSWORD, CONF_USERNAME
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.aiohttp_client import async_create_clientsession
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from ..const import DOMAIN
from .const import HW_VERSION_KEY, SW_VERSION_KEY
from .scraper import (
    StiebelEltronScrapingClient,
    StiebelEltronScrapingClientAuthenticationError,
    StiebelEltronScrapingClientError,
)

_LOGGER = logging.getLogger(__name__)

# The web interface renders every page on request and is slower than Modbus.
HTTP_SCAN_INTERVAL = timedelta(minutes=1)
# Diagnosis, energy balance and messages follow this long after the start.
FIRST_SLOW_PAGES_DELAY = 30


def create_scraping_client(
    hass: HomeAssistant,
    host: str,
    username: str | None,
    password: str | None,
    *,
    auto_cleanup: bool = True,
) -> StiebelEltronScrapingClient:
    """Return a client with its own session.

    The ISG login is a session cookie of an IP host, so the cookie jar has to
    accept those. Created during the entry setup, the session is closed when
    the entry unloads. Without ``auto_cleanup`` the caller closes it with
    :meth:`StiebelEltronScrapingClient.async_close`.
    """
    session = async_create_clientsession(
        hass,
        auto_cleanup=auto_cleanup,
        cookie_jar=aiohttp.CookieJar(unsafe=True),
    )
    return StiebelEltronScrapingClient(
        host=host, session=session, username=username, password=password
    )


class StiebelEltronHttpCoordinator(DataUpdateCoordinator[dict[str, Any]]):
    """Read every page of the ISG web interface once per interval."""

    def __init__(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry,
        client: StiebelEltronScrapingClient,
    ) -> None:
        """Initialize the coordinator."""
        super().__init__(
            hass,
            _LOGGER,
            name=f"{DOMAIN} web interface",
            config_entry=entry,
            update_interval=HTTP_SCAN_INTERVAL,
        )
        self.entry = entry
        self.client = client
        # software versions, shown on the device
        self.device_data: dict[str, Any] = {}

    @classmethod
    def from_entry(
        cls, hass: HomeAssistant, entry: ConfigEntry
    ) -> StiebelEltronHttpCoordinator:
        """Create the coordinator for the host and login of a config entry."""
        client = create_scraping_client(
            hass,
            entry.data[CONF_HOST],
            entry.data.get(CONF_USERNAME),
            entry.data.get(CONF_PASSWORD),
        )
        client.defer_slow_pages(FIRST_SLOW_PAGES_DELAY)
        return cls(hass, entry, client)

    async def _async_update_data(self) -> dict[str, Any]:
        """Read all pages."""
        try:
            data = await self.client.async_fetch_all()
        except StiebelEltronScrapingClientAuthenticationError as exception:
            raise ConfigEntryAuthFailed(exception) from exception
        except StiebelEltronScrapingClientError as exception:
            raise UpdateFailed(exception) from exception
        self._async_refresh_versions()
        return data

    def _async_refresh_versions(self) -> None:
        """Show changed software versions (update, booted ISG) on the device.

        The MAC address and serial number are never read into the data: the
        manufacturer identifies an installation by them.
        """
        versions = self.client.versions()
        changed = {
            key: value
            for key, value in versions.items()
            if self.device_data.get(key) != value
        }
        if not changed:
            return
        self.device_data = {**self.device_data, **changed}
        registry = dr.async_get(self.hass)
        if device := registry.async_get_device_by_identifier(
            (DOMAIN, self.entry.entry_id), self.entry.entry_id
        ):
            registry.async_update_device(
                device.id,
                sw_version=self.device_data.get(SW_VERSION_KEY),
                hw_version=self.device_data.get(HW_VERSION_KEY),
            )


@dataclass
class HttpRuntime:
    """The web interface part of a config entry."""

    coordinator: StiebelEltronHttpCoordinator

    @property
    def client(self) -> StiebelEltronScrapingClient:
        """Return the scraping client."""
        return self.coordinator.client
