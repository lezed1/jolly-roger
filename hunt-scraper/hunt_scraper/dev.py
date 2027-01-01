"""Starts Jolly Roger and the scraper together on this computer, for testing.

    uv run dev

The first time, this makes an admin, a hunt and an API key in the local Jolly
Roger. Options go to the scraper, such as --saved-pages tests/fixtures/all.
"""

import asyncio
import hashlib
import json
import os
import shutil
import signal
import subprocess
import sys
import time
from pathlib import Path

import aiohttp

from . import server

REPO = Path(__file__).resolve().parents[2]
JOLLY_ROGER = "http://localhost:3000"
SETTINGS = Path("state") / "dev.json"

# Only for the Jolly Roger on this computer
EMAIL = "dev@example.com"
PASSWORD = "jollyroger"

STARTUP_SECONDS = 20 * 60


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


async def set_up(session, url: str, saved: dict) -> dict:
    """Returns an API key and hunt to test with, making them if we need to."""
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
                "Your local Jolly Roger already has users, but not the one that "
                f"this script makes ({error}). Either run `meteor reset --db` to "
                "start with an empty database, or start the two separately and "
                "put your own hunt and API key in .env."
            ) from error
        hunt_id = await call(
            ws,
            "Hunts.methods.create",
            {"name": "Scraper test", "mailingLists": [], "hasGuessQueue": False},
        )
        return {"api_key": await call(ws, "APIKeys.method.create"), "hunt_id": hunt_id}


def start_meteor() -> subprocess.Popen:
    meteor = shutil.which("meteor")
    if not meteor:
        raise SetupError(
            "Meteor isn't installed, or isn't on your PATH. To install it, run "
            "`npx meteor`, then open a new terminal."
        )
    installed = REPO / "node_modules" / ".package-lock.json"
    lock = REPO / "package-lock.json"
    if not installed.exists() or installed.stat().st_mtime < lock.stat().st_mtime:
        print("Installing Jolly Roger's packages...", flush=True)
        if subprocess.run([meteor, "npm", "install"], cwd=REPO, check=False).returncode:
            raise SetupError("Installing Jolly Roger's packages failed. See above.")
    print("Starting Jolly Roger. The first time takes several minutes.", flush=True)
    # In its own group, so that Ctrl+C reaches only us and we can stop it properly
    if sys.platform == "win32":
        group = {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP}
    else:
        group = {"start_new_session": True}
    return subprocess.Popen([meteor], cwd=REPO, stdin=subprocess.DEVNULL, **group)


def stop_meteor(process: subprocess.Popen) -> None:
    print("Stopping Jolly Roger...", flush=True)
    if sys.platform == "win32":
        subprocess.run(
            ["taskkill", "/T", "/F", "/PID", str(process.pid)],
            capture_output=True,
            check=False,
        )
    else:
        try:
            os.killpg(process.pid, signal.SIGTERM)
        except ProcessLookupError:
            return
    try:
        process.wait(timeout=20)
    except subprocess.TimeoutExpired:
        process.kill()


async def prepare(process: subprocess.Popen | None, url: str) -> dict:
    async with aiohttp.ClientSession() as session:
        deadline = time.monotonic() + STARTUP_SECONDS
        while await api_status(session, url) is None:
            if process and process.poll() is not None:
                raise SetupError("Jolly Roger stopped. See above for why.")
            if time.monotonic() > deadline:
                raise SetupError("Jolly Roger took too long to start.")
            await asyncio.sleep(2)
        saved = json.loads(SETTINGS.read_text("utf-8")) if SETTINGS.exists() else {}
        settings = await set_up(session, url, saved)
    SETTINGS.parent.mkdir(exist_ok=True)
    SETTINGS.write_text(json.dumps(settings), encoding="utf-8")
    return settings


async def is_running(url: str) -> bool:
    async with aiohttp.ClientSession() as session:
        return await api_status(session, url) is not None


def main():
    if {"-h", "--help"} & set(sys.argv):
        server.main()
    os.chdir(REPO / "hunt-scraper")
    process = None
    try:
        if asyncio.run(is_running(JOLLY_ROGER)):
            print(f"Using the Jolly Roger that's already running at {JOLLY_ROGER}.")
        else:
            process = start_meteor()
        settings = asyncio.run(prepare(process, JOLLY_ROGER))
        os.environ.update(
            JR_URL=JOLLY_ROGER,
            JR_API_KEY=settings["api_key"],
            JR_HUNT_ID=settings["hunt_id"],
        )
        print(
            f"\nJolly Roger is ready: {JOLLY_ROGER}/hunts/{settings['hunt_id']}/puzzles"
            f"\nSign in as {EMAIL} with the password {PASSWORD}, then click Scraper.\n",
            flush=True,
        )
        server.main()
    except SetupError as error:
        sys.exit(f"\n{error}")
    except KeyboardInterrupt:
        pass
    finally:
        if process:
            stop_meteor(process)


if __name__ == "__main__":
    main()
