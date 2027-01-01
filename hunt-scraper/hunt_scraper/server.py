"""Serves the page, and runs an engine behind it for each hunt."""

import argparse
import asyncio
import logging
import os
import re
import sys
import webbrowser
from pathlib import Path
from urllib.parse import unquote, urlsplit

from aiohttp import web

from .client import SavedPagesClient, SiteClient
from .engine import Engine, UserError
from .jolly_roger import JollyRoger, JollyRogerError, PreviewJollyRoger

HERE = Path(__file__).parent


def make_client(settings: dict):
    if settings["saved_pages"]:
        return SavedPagesClient(settings["url"], settings["saved_pages"])
    return SiteClient(
        settings["url"],
        settings["username"],
        settings["password"],
        post_hunt_mode=settings["post_hunt_mode"],
    )


class Scrapers:
    """An engine for each hunt, started when someone first opens its page.

    There's no need to start them sooner, since they'd be in planning mode.
    """

    def __init__(self, defaults: dict, *, api_url: str | None = None, **options):
        self.defaults = defaults
        self.api_url = api_url
        self.options = options
        self.engines: dict[str, Engine] = {}
        self._tasks = []

    def get(self, request: web.Request) -> Engine:
        """Jolly Roger adds these headers, having checked who is asking.

        Without them, someone opened the page directly. They get a preview, which
        has no way to change Jolly Roger.
        """
        hunt_id = request.headers.get("X-Jolly-Roger-Hunt")
        if hunt_id is None:
            return self._engine("preview", PreviewJollyRoger)
        if not re.fullmatch(r"[A-Za-z0-9]+", hunt_id):
            raise web.HTTPBadRequest(text="Bad hunt id")
        url = request.headers["X-Jolly-Roger-Url"]
        api_key = request.headers["X-Jolly-Roger-Api-Key"]
        state_token = request.headers.get("X-Jolly-Roger-State-Token", "")
        engine = self._engine(
            f"hunt:{hunt_id}",
            lambda: JollyRoger(url, api_key, hunt_id, state_token, self.api_url),
        )
        hunt_site = request.headers.get("X-Jolly-Roger-Hunt-Site") or None
        engine.connect(
            url=url, api_key=api_key, state_token=state_token, hunt_site=hunt_site
        )
        return engine

    def _engine(self, name, make_jolly_roger) -> Engine:
        if name not in self.engines:
            engine = self.engines[name] = Engine(
                make_client,
                make_jolly_roger(),
                defaults=self.defaults,
                **self.options,
            )
            self._tasks.append(asyncio.create_task(engine.run()))
        return self.engines[name]

    async def close(self) -> None:
        for task in self._tasks:
            task.cancel()
        for engine in self.engines.values():
            await engine.close()


SCRAPERS = web.AppKey("scrapers", Scrapers)
HOSTS = web.AppKey("hosts", set)


@web.middleware
async def guard(request: web.Request, handler):
    """Keeps other websites from using this page's buttons through the browser."""
    if request.url.host not in request.app[HOSTS]:
        raise web.HTTPForbidden(text="Unknown host. See --allow-host.")
    if request.method != "GET" and "X-Hunt-Scraper" not in request.headers:
        raise web.HTTPForbidden(text="Missing header")
    return await handler(request)


async def index(request):
    return web.FileResponse(
        HERE / "static" / "index.html",
        headers={
            "Cache-Control": "no-store",
            "Content-Security-Policy": "default-src 'self' 'unsafe-inline'; "
            "frame-ancestors 'none'",
        },
    )


async def get_state(request):
    return web.json_response(request.app[SCRAPERS].get(request).snapshot())


def who(request) -> str | None:
    """Who pressed the button, if they came through Jolly Roger."""
    return unquote(request.headers.get("X-Jolly-Roger-User", "")) or None


def action(run):
    async def handler(request):
        engine = request.app[SCRAPERS].get(request)
        body = await request.json()
        result = None
        try:
            # Finish what we started even if the person closes the page
            result = await asyncio.shield(run(engine, {**body, "by": who(request)}))
        except (UserError, JollyRogerError) as error:
            return web.json_response({"error": str(error)}, status=409)
        return web.json_response({**engine.snapshot(), "result": result})

    return handler


ACTIONS = {
    "refresh": lambda e, _: e.refresh(),
    "accept": lambda e, b: e.accept(b["plan_id"], b["by"]),
    "live": lambda e, b: e.go_live(b["plan_id"]),
    "pause": lambda e, _: e.pause(),
    "leave_off": lambda e, _: e.leave_off(),
    "undo": lambda e, b: e.undo(b["batch_ids"], b["by"]),
    "round": lambda e, b: e.set_round_tag(b["slug"], b["tag"]),
    "puzzle": lambda e, b: e.set_puzzle(b["key"], b["changes"]),
    "settings": lambda e, b: e.set_settings(b),
}


def make_app(scrapers: Scrapers, hosts=()) -> web.Application:
    app = web.Application(middlewares=[guard])
    app[SCRAPERS] = scrapers
    app[HOSTS] = {"localhost", "127.0.0.1", *hosts}
    app.add_routes([web.get("/", index), web.get("/api/state", get_state)])
    for name, run in ACTIONS.items():
        app.router.add_post(f"/api/{name}", action(run))

    async def close(_):
        await scrapers.close()

    app.on_cleanup.append(close)
    return app


def read_env(path: Path) -> dict:
    """Settings from .env, which real environment variables override."""
    values = {}
    if path.exists():
        for line in path.read_text(encoding="utf-8").splitlines():
            name, equals, value = line.strip().partition("=")
            if equals and not name.startswith("#"):
                values[name.strip()] = value.strip().strip("\"'")
    return {**values, **os.environ}


def defaults_from(env: dict) -> dict:
    saved_pages = env.get("HUNT_SAVED_PAGES")
    url = env.get("HUNT_URL") or ("https://hunt.example.com" if saved_pages else "")
    return {
        "url": url,
        "login_host": urlsplit(url).netloc,
        "username": env.get("HUNT_USERNAME") or "",
        "password": env.get("HUNT_PASSWORD") or "",
        "post_hunt_mode": env.get("HUNT_POST_HUNT_MODE", "").lower() == "true",
        "saved_pages": saved_pages,
    }


def main(*, announce=True, api_url: str | None = None):
    args = argparse.ArgumentParser(description=__doc__)
    args.add_argument("--port", type=int, default=8765)
    args.add_argument("--host", default="127.0.0.1", help="address to listen on")
    args.add_argument(
        "--allow-host",
        action="append",
        default=[],
        help="another name that people open this page by",
    )
    args.add_argument("--open", action="store_true", help="open the page in a browser")
    args = args.parse_args()
    for stream in (sys.stdout, sys.stderr):
        # Windows consoles can't show every character in a puzzle's title
        stream.reconfigure(errors="replace")
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
    logging.getLogger("aiohttp.access").setLevel(logging.WARNING)

    env = read_env(Path(".env"))
    scrapers = Scrapers(
        defaults_from(env),
        api_url=api_url,
        poll_seconds=max(10, float(env.get("POLL_SECONDS") or 60)),
        max_new=int(env.get("MAX_NEW_PUZZLES") or 5),
    )
    url = f"http://localhost:{args.port}"
    app = make_app(scrapers, args.allow_host)

    async def ready(_):
        if announce:
            print(
                f"Open this from Jolly Roger, or {url} for a preview "
                "(press Ctrl+C here to stop)",
                flush=True,
            )
        if args.open:
            asyncio.get_running_loop().call_later(1, webbrowser.open, url)

    app.on_startup.append(ready)
    web.run_app(app, host=args.host, port=args.port, print=None)


if __name__ == "__main__":
    main()
