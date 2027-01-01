"""Fetches pages from the hunt site as our team.

Adapted from Client in Checkmate's scraper_types.py (see NOTICE).
"""

import dataclasses
from pathlib import Path
from urllib.parse import urljoin, urlsplit

import aiohttp
from bs4 import BeautifulSoup

from .types import AuthError

CSRF_FIELD = "csrfmiddlewaretoken"


@dataclasses.dataclass
class Page:
    url: str  # after redirects
    requested_url: str
    soup: BeautifulSoup
    text: str

    @property
    def redirected(self) -> bool:
        """Hunt sites often redirect pages we can't see yet instead of failing."""

        def path(url):
            return urlsplit(url).path.rstrip("/")

        return path(self.url) != path(self.requested_url)


class BaseClient:
    def __init__(self, root: str):
        self.root = root.rstrip("/") + "/"
        self._titles: dict[str, str] = {}

    def url(self, link: str) -> str:
        return urljoin(self.root, link.strip())

    async def get(self, link: str) -> Page:
        raise NotImplementedError

    async def title(self, link: str) -> str | None:
        """The title of a puzzle's own page, or None if we can't open the puzzle.

        For links whose text isn't the puzzle's title. Each page is only fetched
        once, so this is cheap to call on every scrape.
        """
        url = self.url(link)
        if url not in self._titles:
            page = await self.get(url)
            if page.redirected or not page.soup.title:
                return None
            self._titles[url] = page.soup.title.get_text(" ", strip=True)
        return self._titles[url] or None

    async def close(self):
        pass


class SiteClient(BaseClient):
    """Logs in on first use, and again if the site logs us out.

    `site` is the parser module, for its LOGIN_PAGE and is_logged_in.
    """

    def __init__(self, root, username, password, *, post_hunt_mode=False):
        super().__init__(root)
        self.username = username
        self.password = password
        self.post_hunt_mode = post_hunt_mode
        self.site = None
        self.session: aiohttp.ClientSession | None = None

    async def _request(self, method, url, **kwargs) -> Page:
        if urlsplit(url)[:2] != urlsplit(self.root)[:2]:
            raise ValueError(f"Not fetching a page on another site: {url}")
        if self.session is None:
            self.session = aiohttp.ClientSession(
                timeout=aiohttp.ClientTimeout(total=30),
                headers={"User-Agent": "hunt-scraper (Jolly Roger)"},
            )
        async with self.session.request(method, url, **kwargs) as resp:
            resp.raise_for_status()
            text = await resp.text()
            return Page(str(resp.url), url, BeautifulSoup(text, "html5lib"), text)

    async def _post_form(self, action: str, page: Page, fields: dict) -> Page:
        token = page.soup.find("input", {"name": CSRF_FIELD})
        if token:
            fields = {**fields, CSRF_FIELD: token["value"]}
        return await self._request(
            "POST", self.url(action), data=fields, headers={"Referer": page.url}
        )

    async def login(self) -> None:
        if not self.username or not self.password:
            raise AuthError("Set HUNT_USERNAME and HUNT_PASSWORD in .env.")
        page = await self._request("GET", self.url(self.site.LOGIN_PAGE))
        if not self.site.is_logged_in(page.soup):
            page = await self._post_form(
                self.site.LOGIN_PAGE,
                page,
                {"username": self.username, "password": self.password},
            )
        if not self.site.is_logged_in(page.soup):
            raise AuthError(
                f"The hunt site didn't accept the login for {self.username!r}. "
                "Check HUNT_USERNAME and HUNT_PASSWORD in .env."
            )
        if self.post_hunt_mode:
            page = await self._request("GET", self.url("/puzzles"))
            form = page.soup.find("form", action="/post-solving-mode")
            enable = form and form.find("input", {"name": "enable"})
            # The form offers the opposite of the mode that we're in
            if enable and enable.get("value") == "true":
                await self._post_form(
                    form["action"], page, {"enable": "true", "return_to": "puzzles"}
                )

    async def get(self, link: str) -> Page:
        url = self.url(link)
        page = await self._request("GET", url)
        if not self.site.is_logged_in(page.soup):
            # Logged out, the site may still show some puzzles, just not ours
            await self.login()
            page = await self._request("GET", url)
            if not self.site.is_logged_in(page.soup):
                raise AuthError(f"Logged in, but {url} doesn't show our team.")
        return page

    async def close(self):
        if self.session is not None:
            await self.session.close()
            self.session = None


class SavedPagesClient(BaseClient):
    """Reads saved pages from a directory: /round/foo is round__foo.html.

    Like the FrHUNTier site, redirects to /puzzles for pages it doesn't have.
    """

    def __init__(self, root, directory):
        super().__init__(root)
        self.directory = Path(directory)
        self.site = None

    async def get(self, link: str) -> Page:
        url = self.url(link)

        def file_for(path):
            return self.directory / (path.strip("/").replace("/", "__") + ".html")

        final, file = url, file_for(urlsplit(url).path)
        if not file.exists():
            final, file = self.url("/puzzles"), file_for("/puzzles")
        text = file.read_text(encoding="utf-8")
        return Page(final, url, BeautifulSoup(text, "html5lib"), text)
