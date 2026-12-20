"""Tests for the requests, checks and errors of the ISG web client."""

import asyncio
from unittest.mock import AsyncMock, MagicMock, patch

import aiohttp
import pytest

from custom_components.stiebel_eltron_isg.http import scraper
from custom_components.stiebel_eltron_isg.http.isg_values import (
    PAGE_DIAGNOSIS_SYSTEM,
    PAGE_INFO_SYSTEM,
)
from custom_components.stiebel_eltron_isg.http.scraper import (
    StiebelEltronScrapingClient,
    StiebelEltronScrapingClientAuthenticationError,
    StiebelEltronScrapingClientCommunicationError,
    StiebelEltronScrapingClientError,
    _parse_pages,
)

ISG_PAGE = "<html><head><title>STIEBEL ELTRON Reglersteuerung</title></head></html>"


class _Response:
    """An aiohttp response that answers with a status and a text."""

    def __init__(self, status: int = 200, text: str = ISG_PAGE) -> None:
        self.status = status
        self._text = text

    def raise_for_status(self) -> None:
        if self.status >= 400:
            raise aiohttp.ClientResponseError(
                MagicMock(), (), status=self.status, message="error"
            )

    async def text(self, **_kwargs: str) -> str:
        return self._text

    async def __aenter__(self) -> _Response:
        return self

    async def __aexit__(self, *_args: object) -> None:
        return None


def _client(request: MagicMock) -> StiebelEltronScrapingClient:
    session = MagicMock()
    session.request = request
    session.close = AsyncMock()
    return StiebelEltronScrapingClient(host="1.2.3.4", session=session)


async def test_request_returns_the_page() -> None:
    """A page is requested with the client's user agent and returned as text."""
    request = MagicMock(return_value=_Response())
    client = _client(request)

    assert await client.async_test_connect() == ISG_PAGE
    assert request.call_args.kwargs["url"] == "http://1.2.3.4/"
    assert "User-Agent" in request.call_args.kwargs["headers"]


@pytest.mark.parametrize("status", [401, 403])
async def test_rejected_login_is_an_authentication_error(status: int) -> None:
    """The ISG refusing access is reported as a wrong login."""
    client = _client(MagicMock(return_value=_Response(status=status)))

    with pytest.raises(StiebelEltronScrapingClientAuthenticationError):
        await client.async_test_connect()


@pytest.mark.parametrize(
    "error",
    [
        _Response(status=500),
        TimeoutError("slow"),
        aiohttp.ClientConnectionError("refused"),
    ],
)
async def test_unreachable_isg_is_a_communication_error(
    error: _Response | Exception,
) -> None:
    """Server errors, timeouts and refused connections cannot reach the ISG."""
    request = (
        MagicMock(return_value=error)
        if isinstance(error, _Response)
        else MagicMock(side_effect=error)
    )

    with pytest.raises(StiebelEltronScrapingClientCommunicationError):
        await _client(request).async_test_connect()


async def test_unexpected_request_error_is_a_client_error() -> None:
    """Any other failure of a request is reported as a client error."""
    client = _client(MagicMock(side_effect=ValueError("odd")))

    with pytest.raises(StiebelEltronScrapingClientError) as raised:
        await client.async_test_connect()
    assert not isinstance(raised.value, StiebelEltronScrapingClientCommunicationError)


@pytest.mark.parametrize(
    "page",
    [
        "<html><body>no title</body></html>",
        "<html><head><title>Router</title></head></html>",
    ],
)
async def test_other_devices_are_not_an_isg(page: str) -> None:
    """A page without the ISG title is not taken for an ISG."""
    client = _client(MagicMock(return_value=_Response(text=page)))

    with pytest.raises(StiebelEltronScrapingClientError):
        await client.async_test_connect()


async def test_close_closes_the_session() -> None:
    """A client used for a check closes its session."""
    client = _client(MagicMock())

    await client.async_close()

    client._session.close.assert_awaited_once()


def test_unknown_language_falls_back_to_english() -> None:
    """A page whose language is not recognised is read as English."""
    assert StiebelEltronScrapingClient._language_of("<html></html>") == "ENGLISH"


def test_a_page_that_fails_to_parse_is_left_out() -> None:
    """One page the parser cannot read does not drop the others."""
    with patch.object(
        scraper, "parse_tables", side_effect=[ValueError("odd"), {"T": {}}]
    ):
        tables = _parse_pages({"broken": "<html/>", "fine": "<html/>"})

    assert tables == {"fine": {"T": {}}}


async def test_rejected_login_stops_the_update() -> None:
    """A wrong login while reading the pages is not hidden as a missing page."""
    client = StiebelEltronScrapingClient(host="1.2.3.4", session=MagicMock())
    client._pages = {"page": "/?s=1,0"}
    client._pages_complete = True

    with (
        patch.object(
            client,
            "_get",
            AsyncMock(side_effect=StiebelEltronScrapingClientAuthenticationError()),
        ),
        pytest.raises(StiebelEltronScrapingClientAuthenticationError),
    ):
        await client.async_fetch_all()


async def test_request_times_out() -> None:
    """A request that never answers ends with the connection timeout."""

    class _Hanging(_Response):
        async def __aenter__(self) -> _Response:
            await asyncio.sleep(10)
            return self

    client = _client(MagicMock(return_value=_Hanging()))

    with (
        patch.object(scraper, "HTTP_CONNECTION_TIMEOUT", 0.01),
        pytest.raises(StiebelEltronScrapingClientCommunicationError),
    ):
        await client.async_test_connect()


async def test_a_poll_stops_reading_at_its_time_limit() -> None:
    """Pages past the time limit are left for the next poll, slow ones too."""
    client = StiebelEltronScrapingClient(host="1.2.3.4", session=MagicMock())
    client._pages = {PAGE_INFO_SYSTEM: "/?s=1,0", PAGE_DIAGNOSIS_SYSTEM: "/?s=2,7"}
    client._pages_complete = True
    get = AsyncMock(return_value=ISG_PAGE)

    with (
        patch.object(client, "_get", get),
        patch.object(scraper, "HTTP_POLL_TIME_LIMIT", -1),
        pytest.raises(StiebelEltronScrapingClientCommunicationError, match="skipped"),
    ):
        await client.async_fetch_all()

    get.assert_not_awaited()
    assert client._slow_read_at is None
