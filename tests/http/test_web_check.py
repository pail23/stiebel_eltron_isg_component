"""Tests for the web interface check of the setup."""

from unittest.mock import AsyncMock, MagicMock, patch

from homeassistant.core import HomeAssistant
import pytest

# Bound at import, before the autouse fixture replaces it in the module.
from custom_components.stiebel_eltron_isg.config_flow import (
    check_web_interface as real_check_web_interface,
)
from custom_components.stiebel_eltron_isg.http.scraper import (
    StiebelEltronScrapingClientAuthenticationError,
    StiebelEltronScrapingClientCommunicationError,
    StiebelEltronScrapingClientError,
)


@pytest.mark.parametrize(
    ("error", "expected"),
    [
        (None, None),
        (StiebelEltronScrapingClientAuthenticationError("login"), "invalid_auth"),
        (StiebelEltronScrapingClientCommunicationError("timeout"), "cannot_connect"),
        (StiebelEltronScrapingClientError("Router"), "cannot_connect"),
        (RuntimeError("odd"), "unknown"),
    ],
)
async def test_web_check_closes_its_session(
    hass: HomeAssistant, error: Exception | None, expected: str | None
) -> None:
    """The setup check closes its session, whether the ISG answered or not."""
    client = MagicMock()
    client.async_test_connect = AsyncMock(side_effect=error)
    client.async_discover_pages = AsyncMock()
    client.async_close = AsyncMock()
    with patch(
        "custom_components.stiebel_eltron_isg.config_flow.create_scraping_client",
        return_value=client,
    ) as create:
        result = await real_check_web_interface(hass, "1.2.3.4", None, None)

    assert result == expected
    assert create.call_args.kwargs == {"auto_cleanup": False}
    client.async_close.assert_awaited_once()
