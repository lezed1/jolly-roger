"""Runs the scraper against a Jolly Roger on this computer, for testing.

compose.yaml uses this. It waits for Jolly Roger to start and, the first time,
makes an admin, a hunt and an API key in it.
"""

import asyncio
import hashlib
import json
import sys
import time
from pathlib import Path

import aiohttp

from . import server

JOLLY_ROGER = "http://localhost:3000"
SETTINGS = Path("state") / "dev.json"

# Only for the Jolly Roger on this computer
EMAIL = "dev@example.com"
PASSWORD = "jollyroger"

STARTUP_SECONDS = 5 * 60


class SetupError(Exception):
    pass


class MethodError(Exception):
    def __init__(self, error: dict):
        super().__init__(error.get("reason") or error.get("message") or str(error))
        self.code = error.get("error")


async def call(ws, method: str, *params):
    """Calls a Meteor method, like Jolly Roger's own pages do."""
    await ws.send_json(
        {"msg": "method", "method": method, "params": list(params), "id": method}
    )
    async for message in ws:
        data = json.loads(message.data)
        if data.get("msg") == "ping":
            await ws.send_json({"msg": "pong"})
        elif data.get("msg") == "result" and data["id"] == method:
            if "error" in data:
                raise MethodError(data["error"])
            return data.get("result")
    raise SetupError("Jolly Roger closed the connection.")


async def new_api_key(ws) -> str:
    # This returns the key's ID. Jolly Roger only tells us the key itself when we
    # subscribe to our keys, like the profile page does.
    key_id = await call(ws, "APIKeys.method.create")
    name = "APIKeys.publications.forSelf"
    await ws.send_json({"msg": "sub", "id": name, "name": name, "params": []})
    async for message in ws:
        data = json.loads(message.data)
        if data.get("msg") == "ping":
            await ws.send_json({"msg": "pong"})
        elif data.get("msg") == "added" and data["id"] == key_id:
            return data["fields"]["key"]
        elif data.get("msg") in ("ready", "nosub"):
            break
    raise SetupError("Jolly Roger didn't send us the API key that it made.")


async def api_status(session, url: str, key: str | None = None):
    """The hunts that an API key can see, or None if Jolly Roger isn't up."""
    headers = {"Authorization": f"Bearer {key}"} if key else {}
    try:
        async with session.get(
            f"{url}/api/hunts",
            headers=headers,
            timeout=aiohttp.ClientTimeout(total=10),
        ) as response:
            if response.status == 200:
                return [h["_id"] for h in (await response.json())["hunts"]]
            # Without a good key, that's how we know it's Jolly Roger answering
            return [] if response.status in (401, 403) else None
    except (aiohttp.ClientError, TimeoutError, OSError):
        return None


async def set_up(session, url: str, saved: dict, hunt_site: str) -> dict:
    """Returns an API key and hunt to test with, making them if we need to.

    Only end_to_end.py uses the key. The scraper gets its own from Jolly Roger.
    """
    if saved:
        hunts = await api_status(session, url, saved["api_key"]) or []
        if saved["hunt_id"] in hunts:
            return saved

    async with session.ws_connect(url.replace("http", "ws", 1) + "/websocket") as ws:
        await ws.send_json({"msg": "connect", "version": "1", "support": ["1"]})
        try:
            await call(
                ws,
                "Users.methods.provisionFirst",
                {"email": EMAIL, "password": PASSWORD},
            )
        except MethodError as error:
            if error.code != 403:  # 403: it already has users
                raise
        digest = hashlib.sha256(PASSWORD.encode()).hexdigest()
        try:
            await call(
                ws,
                "login",
                {
                    "user": {"email": EMAIL},
                    "password": {"digest": digest, "algorithm": "sha-256"},
                },
            )
        except MethodError as error:
            raise SetupError(
                "The local Jolly Roger already has users, but not the one that we "
                f"make ({error}). To start with an empty database, run "
                "`docker compose down --volumes`."
            ) from error
        hunt_id = await call(
            ws,
            "Hunts.methods.create",
            {
                "name": "Scraper test",
                "mailingLists": [],
                "hasGuessQueue": False,
                "homepageUrl": hunt_site,
            },
        )
        return {"api_key": await new_api_key(ws), "hunt_id": hunt_id}


async def prepare(url: str) -> dict:
    env = server.read_env(Path(".env"))
    hunt_site = server.defaults_from(env)["url"] or "https://mitmysteryfrhuntier.com"
    async with aiohttp.ClientSession() as session:
        if await api_status(session, url) is None:
            print(f"Waiting for Jolly Roger at {url}...", flush=True)
        deadline = time.monotonic() + STARTUP_SECONDS
        while await api_status(session, url) is None:
            if time.monotonic() > deadline:
                raise SetupError(f"There's no Jolly Roger at {url}.")
            await asyncio.sleep(2)
        saved = json.loads(SETTINGS.read_text("utf-8")) if SETTINGS.exists() else {}
        settings = await set_up(session, url, saved, hunt_site)
    SETTINGS.parent.mkdir(exist_ok=True)
    SETTINGS.write_text(json.dumps(settings), encoding="utf-8")
    return settings


def main():
    try:
        settings = asyncio.run(prepare(JOLLY_ROGER))
    except SetupError as error:
        sys.exit(f"\n{error}")
    print(
        f"\nReady! Open {JOLLY_ROGER}/hunts/{settings['hunt_id']}/puzzles"
        f"\nSign in as {EMAIL} with the password {PASSWORD}, then click Scraper.\n",
        flush=True,
    )
    server.main(announce=False, api_url=JOLLY_ROGER)


if __name__ == "__main__":
    main()
