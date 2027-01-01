"""Talks to Jolly Roger's REST API."""

import itertools

import aiohttp


class JollyRogerError(Exception):
    def __init__(self, message, status=None):
        super().__init__(message)
        self.status = status


class JollyRoger:
    def __init__(self, url: str, api_key: str, hunt_id: str):
        self.url = url.rstrip("/")
        self.hunt_id = hunt_id
        self.api_key = api_key
        self._session: aiohttp.ClientSession | None = None

    def puzzle_url(self, puzzle_id: str) -> str | None:
        return f"{self.url}/hunts/{self.hunt_id}/puzzles/{puzzle_id}"

    async def _call(self, method: str, path: str, body=None):
        if self._session is None:
            self._session = aiohttp.ClientSession(
                # Making a puzzle also makes its Google Sheet, which can be slow
                timeout=aiohttp.ClientTimeout(total=90),
            )
        try:
            async with self._session.request(
                method,
                f"{self.url}/api/hunts/{self.hunt_id}/puzzles{path}",
                json=body,
                headers={"Authorization": f"Bearer {self.api_key}"},
            ) as resp:
                if resp.status != 200:
                    hint = {
                        401: " (is the last person who used this page still an "
                        "operator of this hunt?)",
                        403: " (is the last person who used this page still in "
                        "this hunt? If so, reload the page)",
                    }.get(resp.status, "")
                    raise JollyRogerError(
                        f"Jolly Roger answered {resp.status} {resp.reason}{hint}",
                        resp.status,
                    )
                if resp.content_type != "application/json":
                    # An unknown API path gets the web app's HTML
                    raise JollyRogerError(
                        "Jolly Roger doesn't have the endpoints that we need. Is it "
                        "running the version from this branch?"
                    )
                return await resp.json()
        except (aiohttp.ClientError, TimeoutError) as error:
            raise JollyRogerError(
                f"Couldn't reach Jolly Roger: {error or type(error).__name__}"
            ) from error

    async def list_puzzles(self) -> list[dict]:
        return (await self._call("GET", ""))["puzzles"]

    async def create_puzzle(self, *, title: str, url: str, tags: list[str]) -> str:
        body = {
            "title": title,
            "url": url,
            "tags": tags,
            "expectedAnswerCount": 1,
            "docType": "spreadsheet",
        }
        return (await self._call("POST", "", body))["id"]

    async def delete_puzzle(self, puzzle_id: str) -> None:
        await self._call("DELETE", f"/{puzzle_id}")

    async def close(self):
        if self._session is not None:
            await self._session.close()


class PreviewJollyRoger:
    """Stands in for Jolly Roger in previews and tests. Forgets on exit."""

    url = None
    hunt_id = "preview"

    def __init__(self):
        self.puzzles: dict[str, dict] = {}
        self._ids = itertools.count(1)

    def puzzle_url(self, puzzle_id):
        return None

    async def list_puzzles(self):
        return [dict(p) for p in self.puzzles.values()]

    async def create_puzzle(self, *, title, url, tags):
        if any(p["url"] == url for p in self.puzzles.values()):
            raise JollyRogerError("Jolly Roger answered 409 Conflict", 409)
        puzzle_id = f"preview{next(self._ids)}"
        self.puzzles[puzzle_id] = {
            "_id": puzzle_id,
            "title": title,
            "url": url,
            "tags": list(tags),
            "answers": [],
        }
        return puzzle_id

    async def delete_puzzle(self, puzzle_id):
        if self.puzzles.pop(puzzle_id, None) is None:
            raise JollyRogerError("Jolly Roger answered 404 Not Found", 404)

    async def close(self):
        pass
