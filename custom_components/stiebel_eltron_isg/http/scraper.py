"""Stiebel Eltron ISG scraping client."""

from __future__ import annotations

import asyncio
import re
import socket
import time

import aiohttp
import bs4

from .const import (
    EXPECTED_HTML_TITLE,
    EXPECTED_TECALOR_HTML_TITLE,
    HTTP_CONNECTION_TIMEOUT,
    HTTP_POLL_TIME_LIMIT,
    HW_VERSION_KEY,
    INFO_SYSTEM_PATH,
    LOGGER,
    SW_VERSION_KEY,
)
from .isg_values import (
    DEFAULT_PAGES,
    PAGE_DIAGNOSIS_SYSTEM,
    PAGE_INFO_HEATPUMP,
    PAGE_INFO_SYSTEM,
    PAGE_MESSAGES,
    SLOW_PAGES,
    PageTables,
    detect_language,
    discover_pages,
    extract_hardware_version,
    extract_values,
    extract_version,
    parse_message_list,
    parse_tables,
)

# pages that change slowly (versions, energy balance, message list) are read
# this often instead of on every update
SLOW_PAGE_INTERVAL = 600  # seconds


class StiebelEltronScrapingClientError(Exception):
    """Exception to indicate a general scraping error."""


class StiebelEltronScrapingClientCommunicationError(
    StiebelEltronScrapingClientError,
):
    """Exception to indicate a communication error."""


class StiebelEltronScrapingClientAuthenticationError(
    StiebelEltronScrapingClientError,
):
    """Exception to indicate an authentication error."""


def _verify_response_or_raise(response: aiohttp.ClientResponse) -> None:
    """Verify that the response is valid."""
    if response.status in (401, 403):
        msg = "Invalid credentials"
        raise StiebelEltronScrapingClientAuthenticationError(
            msg,
        )
    response.raise_for_status()


# The ISG answers every page with this login form while not logged in
LOGIN_FORM_PATTERN = re.compile(
    r'id="loginscreen"|<input[^>]+name="pass"', re.IGNORECASE
)


def is_login_page(page_content: str) -> bool:
    """Return True if the ISG asks for a login instead of showing the page."""
    return bool(LOGIN_FORM_PATTERN.search(page_content))


def _parse_pages(responses: dict[str, str]) -> dict[str, PageTables]:
    """Parse the tables of every page read; a page that fails is left out."""
    tables: dict[str, PageTables] = {}
    for page, response in responses.items():
        try:
            tables[page] = (
                parse_message_list(response)
                if page == PAGE_MESSAGES
                else parse_tables(response)
            )
        except Exception:  # noqa: BLE001 - one odd page must not break all
            LOGGER.warning("Could not parse ISG page %s", page, exc_info=True)
    return tables


class StiebelEltronScrapingClient:
    """Scrape data from the Stiebel Eltron ISG web portal."""

    def __init__(
        self,
        host: str,
        session: aiohttp.ClientSession,
        username: str | None = None,
        password: str | None = None,
    ) -> None:
        """Stiebel Eltron scraping client.

        If the ISG is protected by a login, the session must keep cookies of
        IP hosts (``aiohttp.CookieJar(unsafe=True)``): the login is a PHP
        session cookie.
        """
        self._host = host
        # an IPv6 address needs brackets in a URL
        self._base_url = (
            f"http://[{host}]"
            if host.count(":") > 1 and "[" not in host
            else f"http://{host}"
        )
        self._session = session
        self._username = username
        self._password = password
        self._pages: dict[str, str] | None = None
        # None: menu not read yet, False: read while incomplete (booting ISG)
        self._pages_complete: bool | None = None
        self._slow_tables: dict[str, PageTables] = {}
        self._slow_read_at: float | None = None
        # kept for diagnostics
        self.language: str | None = None
        self.last_tables: dict[str, PageTables] = {}

    @property
    def pages(self) -> dict[str, str] | None:
        """Return the page ids in use (after the first fetch)."""
        return self._pages

    async def async_close(self) -> None:
        """Close the session of a client used only for a check."""
        await self._session.close()

    async def async_test_connect(self) -> str:
        """Test that the host is an ISG; return the start page."""
        response = await self._get("/")
        await asyncio.get_running_loop().run_in_executor(
            None, self._check_title, response
        )
        LOGGER.debug(
            "Connection test to %s successful, found language '%s'",
            self._host,
            self._language_of(response),
        )
        return response

    async def async_discover_pages(self) -> dict[str, str]:
        """Read the navigation menu to find the page ids of this controller.

        Menu ids differ between controller generations (WPM4 vs. WPM 3i), see
        :func:`discover_pages`. Falls back to the WPM4 defaults on errors.
        While the ISG or the heat pump manager is still booting the menu can be
        incomplete; the menu is then read again on the next update.
        """
        try:
            menu = await self._get(INFO_SYSTEM_PATH)
            pages = await asyncio.get_running_loop().run_in_executor(
                None, discover_pages, menu
            )
        except StiebelEltronScrapingClientAuthenticationError:
            raise
        except StiebelEltronScrapingClientError as exception:
            LOGGER.debug(
                "Could not read ISG menu, using default page ids: %s", exception
            )
            pages = {}

        self._pages_complete = PAGE_INFO_HEATPUMP in pages
        if self._pages_complete:
            self._pages = pages
        else:
            LOGGER.debug("ISG menu incomplete, reading it again on next update")
            self._pages = self._pages or {**DEFAULT_PAGES, **pages}
        LOGGER.debug("Using ISG pages: %s", self._pages)
        return self._pages

    async def async_fetch_all(self) -> dict[str, float | str | bool]:
        """Scrape all values from the ISG web portal.

        Every page is fetched once; slow pages only every few minutes, their
        last tables are used in between. A page that fails to load or parse
        only drops its own values; the update fails only if no page could be
        read.
        """
        if not self._pages_complete:
            await self.async_discover_pages()
        pages = self._pages or DEFAULT_PAGES
        read_slow = (
            self._slow_read_at is None
            or time.monotonic() - self._slow_read_at >= SLOW_PAGE_INTERVAL
        )

        responses, errors, read_slow = await self._read_pages(pages, read_slow)
        if not any(page not in SLOW_PAGES for page in responses):
            msg = "No ISG page could be read: " + "; ".join(errors)
            raise StiebelEltronScrapingClientCommunicationError(msg)
        if errors:
            LOGGER.debug("Some ISG pages could not be read: %s", errors)
        if read_slow:
            self._slow_read_at = time.monotonic()

        # Parsing the HTML takes a while on a full read; keep it off the
        # event loop.
        tables = await asyncio.get_running_loop().run_in_executor(
            None, _parse_pages, responses
        )
        if read_slow:
            self._slow_tables = {
                page: table for page, table in tables.items() if page in SLOW_PAGES
            }
        tables = {**self._slow_tables, **tables}

        first_page = responses.get(PAGE_INFO_SYSTEM) or next(iter(responses.values()))
        self.language = self._language_of(first_page)
        self.last_tables = tables

        result = extract_values(tables, self.language)
        LOGGER.debug("Scraped data: %s", result)
        return result

    async def _read_pages(
        self, pages: dict[str, str], read_slow: bool
    ) -> tuple[dict[str, str], list[str], bool]:
        """Read the pages of one poll; return them, the errors and read_slow.

        A hanging ISG must not add up a timeout for every page: pages past
        the poll's time limit are left for the next poll, and if a slow page
        is among them, all slow pages are read again with the next poll.
        """
        responses: dict[str, str] = {}
        errors: list[str] = []
        deadline = time.monotonic() + HTTP_POLL_TIME_LIMIT
        for page, path in pages.items():
            if page in SLOW_PAGES and not read_slow:
                continue
            if time.monotonic() >= deadline:
                errors.append(f"{page} ({path}): skipped, poll took too long")
                read_slow = read_slow and page not in SLOW_PAGES
                continue
            try:
                responses[page] = await self._get(path)
            except StiebelEltronScrapingClientAuthenticationError:
                raise
            except StiebelEltronScrapingClientError as exception:
                errors.append(f"{page} ({path}): {exception}")
        return responses, errors, read_slow

    def defer_slow_pages(self, seconds: float) -> None:
        """Read the slow pages only after ``seconds``.

        Used for the first update after setup: an ISG answers slowly, and
        Home Assistant waits for that update before it finishes starting.
        Zero reads them with the next update.
        """
        self._slow_read_at = time.monotonic() - SLOW_PAGE_INTERVAL + seconds

    def versions(self) -> dict[str, str]:
        """Return ISG and heat pump manager software of the last update."""
        return self._versions_of(self.last_tables.get(PAGE_DIAGNOSIS_SYSTEM, {}))

    async def _get(self, path: str) -> str:
        """Fetch one page of the ISG, logging in first if it asks for it."""
        url = f"{self._base_url}{path}"
        response = await self._api_wrapper(method="GET", url=url)
        if not is_login_page(response):
            return response

        await self._login(url)
        response = await self._api_wrapper(method="GET", url=url)
        if is_login_page(response):
            msg = "Login to the ISG failed, check user name and password"
            raise StiebelEltronScrapingClientAuthenticationError(msg)
        return response

    async def _login(self, url: str) -> None:
        """Log in with the ISG login form (it posts to the page itself)."""
        if not self._username or not self._password:
            msg = "The ISG requires a login, but no user name and password are set"
            raise StiebelEltronScrapingClientAuthenticationError(msg)
        LOGGER.debug("Logging in to the ISG at %s", self._host)
        await self._api_wrapper(
            method="POST",
            url=url,
            form={"make": "send", "user": self._username, "pass": self._password},
        )

    def _check_title(self, response: str) -> None:
        """Check if the title matches the expected."""
        soup = bs4.BeautifulSoup(response, "html.parser")
        title = soup.title.string if soup.title and soup.title.string else None
        LOGGER.debug(
            "Potential ISG replied with an HTML doc containing title: %s", title
        )
        if not title:
            error_msg = "No title found, this does not look like an ISG device"
            raise StiebelEltronScrapingClientError(error_msg)
        if not (EXPECTED_HTML_TITLE in title or EXPECTED_TECALOR_HTML_TITLE in title):
            raise StiebelEltronScrapingClientError(title)

    @staticmethod
    def _language_of(page_content: str) -> str:
        """Return the ISG UI language of a page, defaulting to English."""
        language = detect_language(page_content)
        if language is None:
            LOGGER.warning("Could not detect the ISG language, defaulting to English")
            return "ENGLISH"
        return language

    def _versions_of(self, tables: PageTables) -> dict[str, str]:
        result = {}
        if version := extract_version(tables, self.language):
            result[SW_VERSION_KEY] = version
        if hardware := extract_hardware_version(tables):
            result[HW_VERSION_KEY] = hardware
        return result

    async def _api_wrapper(
        self,
        method: str,
        url: str,
        form: dict[str, str] | None = None,
    ) -> str:
        """Request a page of the ISG and return its HTML."""
        try:
            headers = {"User-Agent": "StiebelEltronScrapingClient/1.0"}

            async with (
                asyncio.timeout(HTTP_CONNECTION_TIMEOUT),
                # context manager: the connection is released on errors too
                self._session.request(
                    method=method,
                    url=url,
                    headers=headers,
                    data=form,
                ) as response,
            ):
                _verify_response_or_raise(response)
                return await response.text(encoding="utf-8", errors="replace")

        except TimeoutError as exception:
            msg = f"Timeout error fetching information - {exception}"
            raise StiebelEltronScrapingClientCommunicationError(
                msg,
            ) from exception

        except (aiohttp.ClientError, socket.gaierror) as exception:
            msg = f"Error fetching information - {exception}"
            raise StiebelEltronScrapingClientCommunicationError(
                msg,
            ) from exception

        except StiebelEltronScrapingClientError:
            # a rejected login stays a login error
            raise

        except Exception as exception:  # pylint: disable=broad-except
            msg = f"Something really wrong happened! - {exception}"
            raise StiebelEltronScrapingClientError(
                msg,
            ) from exception
