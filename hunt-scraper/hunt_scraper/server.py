"""Serves the page, and runs the engine behind it."""

import argparse
import asyncio
import logging
import os
import sys
import webbrowser
from pathlib import Path
from urllib.parse import unquote

from aiohttp import web

from .client import SavedPagesClient, SiteClient
from .engine import Engine, UserError
from .jolly_roger import JollyRoger, PreviewJollyRoger

HERE = Path(__file__).parent
ENGINE = web.AppKey("engine", Engine)
HOSTS = web.AppKey("hosts", set)


@web.middleware
async def guard(request: web.Request, handler):
    """Keeps other websites from using this page's buttons through the browser."""
    if request.url.host not in request.app[HOSTS]:
        raise web.HTTPForbidden(text="Unknown host. See --allow-host.")
    if request.method != "GET" and "X-Hunt-Scraper" not in request.headers:
        raise web.HTTPForbidden(text="Missing header")
    # Jolly Roger adds this when it passes on a request, having checked that the
    # person can add and delete puzzles in this hunt
    hunt = request.headers.get("X-Jolly-Roger-Hunt")
    ours = request.app[ENGINE].jr.hunt_id
    if hunt is not None and ours not in (hunt, PreviewJollyRoger.hunt_id):
        raise web.HTTPForbidden(text="This scraper is set up for another hunt.")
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
    return web.json_response(request.app[ENGINE].snapshot())


def who(request) -> str | None:
    """Who pressed the button, if they came through Jolly Roger."""
    return unquote(request.headers.get("X-Jolly-Roger-User", "")) or None


def action(run):
    async def handler(request):
        engine = request.app[ENGINE]
        body = await request.json()
        result = None
        try:
            # Finish what we started even if the person closes the page
            result = await asyncio.shield(run(engine, {**body, "by": who(request)}))
        except UserError as error:
            return web.json_response({"error": str(error)}, status=409)
        return web.json_response({**engine.snapshot(), "result": result})

    return handler


def make_app(engine: Engine, hosts=()) -> web.Application:
    app = web.Application(middlewares=[guard])
    app[ENGINE] = engine
    app[HOSTS] = {"localhost", "127.0.0.1", *hosts}
    app.add_routes(
        [
            web.get("/", index),
            web.get("/api/state", get_state),
            web.post("/api/refresh", action(lambda e, _: e.refresh())),
            web.post(
                "/api/accept", action(lambda e, b: e.accept(b["plan_id"], b["by"]))
            ),
            web.post("/api/live", action(lambda e, b: e.go_live(b["plan_id"]))),
            web.post("/api/pause", action(lambda e, _: e.pause())),
            web.post("/api/undo", action(lambda e, b: e.undo(b["batch_ids"], b["by"]))),
            web.post(
                "/api/round", action(lambda e, b: e.set_round_tag(b["slug"], b["tag"]))
            ),
            web.post(
                "/api/puzzle", action(lambda e, b: e.set_puzzle(b["key"], b["changes"]))
            ),
        ]
    )

    async def background(app):
        task = asyncio.create_task(engine.run())
        yield
        task.cancel()
        await engine.close()

    app.cleanup_ctx.append(background)
    return app


def parse_env(text: str) -> dict:
    values = {}
    for line in text.splitlines():
        name, equals, value = line.strip().partition("=")
        if equals and not name.startswith("#"):
            values[name.strip()] = value.strip().strip("\"'")
    return values


def read_ssm_parameter(name: str) -> str:
    """On AWS, all of .env is in one encrypted Systems Manager parameter."""
    import boto3

    ssm = boto3.client("ssm")
    try:
        response = ssm.get_parameter(Name=name, WithDecryption=True)
    except ssm.exceptions.ParameterNotFound:
        print(f"There's no SSM parameter called {name}, so this is a preview.")
        return ""
    return response["Parameter"]["Value"]


def read_env(path: Path) -> dict:
    """Settings from .env and SSM, which real environment variables override."""
    values = parse_env(path.read_text(encoding="utf-8")) if path.exists() else {}
    if parameter := os.environ.get("SETTINGS_SSM_PARAMETER"):
        values.update(parse_env(read_ssm_parameter(parameter)))
    return {**values, **os.environ}


def main(*, announce=True):
    args = argparse.ArgumentParser(description=__doc__)
    args.add_argument("--port", type=int, default=8765)
    args.add_argument("--host", default="127.0.0.1", help="address to listen on")
    args.add_argument(
        "--allow-host",
        action="append",
        default=[],
        help="another name that people open this page by. There is no login, so "
        "anyone who can open the page can use it",
    )
    args.add_argument(
        "--saved-pages",
        metavar="DIR",
        help="read saved pages instead of the hunt site, such as tests/fixtures/all",
    )
    args.add_argument(
        "--preview",
        action="store_true",
        help="use a pretend Jolly Roger even if .env has a real one",
    )
    args.add_argument("--open", action="store_true", help="open the page in a browser")
    args = args.parse_args()
    for stream in (sys.stdout, sys.stderr):
        # Windows consoles can't show every character in a puzzle's title
        stream.reconfigure(errors="replace")
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
    logging.getLogger("aiohttp.access").setLevel(logging.WARNING)

    env = read_env(Path(".env"))
    root = env.get("HUNT_URL") or "https://mitmysteryfrhuntier.com"
    saved_pages = args.saved_pages or env.get("HUNT_SAVED_PAGES")
    if saved_pages:
        client = SavedPagesClient(root, saved_pages)
    else:
        client = SiteClient(
            root,
            env.get("HUNT_USERNAME"),
            env.get("HUNT_PASSWORD"),
            post_hunt_mode=env.get("HUNT_POST_HUNT_MODE", "").lower() == "true",
        )

    settings = [env.get(k) for k in ("JR_URL", "JR_API_KEY", "JR_HUNT_ID")]
    if args.preview or not any(settings):
        jolly_roger, state_path = PreviewJollyRoger(), None
    elif all(settings):
        jolly_roger = JollyRoger(*settings)
        state_path = Path("state") / f"{jolly_roger.hunt_id}.json"
    else:
        raise SystemExit("Set all of JR_URL, JR_API_KEY and JR_HUNT_ID, or none.")

    engine = Engine(
        client,
        jolly_roger,
        state_path=state_path,
        poll_seconds=max(10, float(env.get("POLL_SECONDS") or 60)),
        max_new=int(env.get("MAX_NEW_PUZZLES") or 5),
    )
    url = f"http://localhost:{args.port}"
    app = make_app(engine, args.allow_host)

    async def ready(_):
        if announce:
            print(f"Open {url} (press Ctrl+C here to stop)", flush=True)
        if args.open:
            asyncio.get_running_loop().call_later(1, webbrowser.open, url)

    app.on_startup.append(ready)
    web.run_app(app, host=args.host, port=args.port, print=None)


if __name__ == "__main__":
    main()
