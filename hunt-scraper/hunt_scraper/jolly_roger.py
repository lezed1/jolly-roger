"""Talks to Jolly Roger's REST API."""

import itertools
import json
import secrets

import aiohttp


class JollyRogerError(Exception):
    def __init__(self, message, status=None):
        super().__init__(message)
        self.status = status


class TakenOverError(JollyRogerError):
    """Another scraper has loaded our state since we did."""


class JollyRoger:
    def __init__(
        self,
        url: str,
        api_key: str,
        hunt_id: str,
        state_token: str = "",
        api_url: str | None = None,
    ):
        self.url = url.rstrip("/")
        self.api_url = api_url  # if we can't reach it where people do
        self.hunt_id = hunt_id
        self.api_key = api_key
        self.state_token = state_token  # lets us keep our state in Jolly Roger
        self._writer = ""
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
                f"{self.api_url or self.url}/api/hunts/{self.hunt_id}{path}",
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
        return (await self._call("GET", "/puzzles"))["puzzles"]

    async def create_puzzle(self, *, title: str, url: str, tags: list[str]) -> str:
        body = {
            "title": title,
            "url": url,
            "tags": tags,
            "expectedAnswerCount": 1,
            "docType": "spreadsheet",
        }
        return (await self._call("POST", "/puzzles", body))["id"]

    async def delete_puzzle(self, puzzle_id: str) -> None:
        await self._call("DELETE", f"/puzzles/{puzzle_id}")

    async def load_state(self) -> tuple[dict, list[str] | None]:
        """Gets what we saved, and stops any scraper that loaded it before us from
        saving over it.

        Also says why live mode is paused, if Jolly Roger is telling people so.
        """
        writer = secrets.token_hex(16)
        body = {"token": self.state_token, "writer": writer}
        reply = await self._call("POST", "/scraperState/load", body)
        self._writer = writer
        saved = reply["state"]
        return json.loads(saved) if saved else {}, reply.get("pauseReasons")

    async def save_state(self, state: dict) -> None:
        await self._put("/scraperState", {"state": json.dumps(state)})

    async def report_status(self, status: dict) -> None:
        """Says whether live mode is on, so that Jolly Roger can tell people when it
        pauses. Expected after every check while it's on, or else it assumes that we
        crashed."""
        await self._put("/scraperState/status", {"status": status})

    async def _put(self, path: str, body: dict) -> None:
        body = {"token": self.state_token, "writer": self._writer, **body}
        try:
            await self._call("PUT", path, body)
        except JollyRogerError as error:
            if error.status == 409:
                raise TakenOverError(
                    "The scraper was started somewhere else too, and that one has "
                    "taken over. Check the site again to use this one.",
                    409,
                ) from error
            raise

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
        self._state = "{}"
        self.status = {"mode": "off"}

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

    async def load_state(self):
        if self.status["mode"] == "live":
            self.status = {"mode": "paused", "reasons": ["The scraper restarted."]}
        return json.loads(self._state), self.status.get("reasons")

    async def save_state(self, state):
        self._state = json.dumps(state)

    async def report_status(self, status):
        self.status = status

    async def close(self):
        pass
