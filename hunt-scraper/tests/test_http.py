"""The real clients and server, against stand-ins for both sites."""

import pytest
from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

from hunt_scraper import parser, server
from hunt_scraper.client import SiteClient
from hunt_scraper.jolly_roger import JollyRoger, JollyRogerError
from hunt_scraper.server import make_app
from hunt_scraper.types import AuthError

from .conftest import FIXTURES

LOGIN = """<form method="post"><input type="hidden" name="csrfmiddlewaretoken"
value="secret"><input name="username"><input name="password"></form>"""


@pytest.fixture
async def hunt_site():
    """Like the real one: shows everything until you join post-hunt mode."""
    sessions = {}

    async def login(request):
        if request.method == "POST":
            form = await request.post()
            if (
                form["csrfmiddlewaretoken"] == "secret"
                and form["username"] == "team"
                and form["password"] == "right"
            ):
                session = str(len(sessions))
                sessions[session] = "all"
                response = web.HTTPFound("/puzzles")
                response.set_cookie("sessionid", session)
                raise response
        return web.Response(text=LOGIN, content_type="text/html")

    async def post_hunt_mode(request):
        form = await request.post()
        enable = form["enable"] == "true"
        sessions[request.cookies["sessionid"]] = "early" if enable else "all"
        raise web.HTTPFound("/puzzles")

    async def page(request):
        view = sessions.get(request.cookies.get("sessionid"))
        file = request.path.strip("/").replace("/", "__") + ".html"
        path = FIXTURES / (view or "all") / file
        if not path.exists():
            raise web.HTTPFound("/puzzles")
        text = path.read_text(encoding="utf-8")
        if not view:
            text = text.replace("nav-team-name", "logged-out")
        return web.Response(text=text, content_type="text/html")

    app = web.Application()
    app.add_routes(
        [
            web.route("*", "/login", login),
            web.post("/post-solving-mode", post_hunt_mode),
            web.get("/{path:.*}", page),
        ]
    )
    async with TestServer(app) as server:
        server.sessions = sessions
        yield server


@pytest.fixture
async def site_client(hunt_site):
    clients = []

    def make(password="right", **kwargs):
        client = SiteClient(str(hunt_site.make_url("/")), "team", password, **kwargs)
        # Test servers use an IP address, which cookies need permission for
        import aiohttp

        client.session = aiohttp.ClientSession(
            cookie_jar=aiohttp.CookieJar(unsafe=True)
        )
        client.site = parser
        clients.append(client)
        return client

    yield make
    for client in clients:
        await client.close()


async def test_logs_in_and_reads_the_site(site_client):
    assert len((await parser.parse(site_client())).puzzles) == 14


async def test_joins_post_hunt_mode(site_client):
    client = site_client(post_hunt_mode=True)
    assert len((await parser.parse(client)).puzzles) == 7
    # Logging in again while in that mode must not switch it back off
    await client.login()
    assert len((await parser.parse(client)).puzzles) == 7


async def test_logs_in_again_when_logged_out(site_client, hunt_site):
    client = site_client()
    await parser.parse(client)
    hunt_site.sessions.clear()
    assert len((await parser.parse(client)).puzzles) == 14


async def test_wrong_password(site_client):
    with pytest.raises(AuthError, match="didn't accept"):
        await parser.parse(site_client("wrong"))


async def test_only_fetches_from_the_hunt_site(site_client):
    with pytest.raises(ValueError):
        await site_client().get("https://example.com/puzzle/x")


async def test_jolly_roger_client():
    calls = []

    async def handler(request):
        assert request.headers["Authorization"] == "Bearer key"
        body = await request.json() if request.can_read_body else None
        calls.append((request.method, request.path, body))
        if request.method == "GET":
            return web.json_response({"puzzles": []})
        if body and body["title"] == "twice":
            raise web.HTTPConflict
        return web.json_response({"id": "abc"})

    app = web.Application()
    app.router.add_route("*", "/{path:.*}", handler)
    async with TestServer(app) as server:
        jr = JollyRoger(str(server.make_url("/")), "key", "hunt1")
        assert await jr.list_puzzles() == []
        assert await jr.create_puzzle(title="t", url="https://x.com", tags=[]) == "abc"
        await jr.delete_puzzle("abc")
        with pytest.raises(JollyRogerError) as error:
            await jr.create_puzzle(title="twice", url="https://x.com", tags=[])
        assert error.value.status == 409
        await jr.close()
    assert calls[:3] == [
        ("GET", "/api/hunts/hunt1/puzzles", None),
        (
            "POST",
            "/api/hunts/hunt1/puzzles",
            {
                "title": "t",
                "url": "https://x.com",
                "tags": [],
                "expectedAnswerCount": 1,
                "docType": "spreadsheet",
            },
        ),
        ("DELETE", "/api/hunts/hunt1/puzzles/abc", None),
    ]


async def test_page_buttons(make_engine, jr):
    engine = make_engine()
    async with TestClient(TestServer(make_app(engine))) as page:
        assert (await page.get("/")).status == 200
        # Another website can't add this header without our permission
        assert (await page.post("/api/refresh", json={})).status == 403
        assert (
            await page.get("/api/state", headers={"Host": "evil.example"})
        ).status == 403

        ours = {"X-Hunt-Scraper": "1"}
        state = await (await page.post("/api/refresh", json={}, headers=ours)).json()
        accept = {"plan_id": state["plan"]["id"]}
        state = await (await page.post("/api/accept", json=accept, headers=ours)).json()
        assert len(jr.puzzles) == 7
        stale = await page.post("/api/accept", json=accept, headers=ours)
        assert stale.status == 409
        undo = {"batch_ids": [state["batches"][0]["id"]]}
        state = await (await page.post("/api/undo", json=undo, headers=ours)).json()
        assert state["result"]["deleted"] == 7
        assert jr.puzzles == {}


async def test_requests_through_jolly_roger(make_engine, jr, monkeypatch):
    monkeypatch.setattr(jr, "hunt_id", "hunt1")
    engine = make_engine()
    async with TestClient(TestServer(make_app(engine))) as page:
        other = {"X-Jolly-Roger-Hunt": "hunt2"}
        assert (await page.get("/", headers=other)).status == 403
        ours = {
            "X-Hunt-Scraper": "1",
            "X-Jolly-Roger-Hunt": "hunt1",
            "X-Jolly-Roger-User": "Zo%C3%AB",
        }
        assert (await page.get("/", headers=ours)).status == 200
        state = await (await page.post("/api/refresh", json={}, headers=ours)).json()
        accept = {"plan_id": state["plan"]["id"]}
        state = await (await page.post("/api/accept", json=accept, headers=ours)).json()
        assert state["batches"][0]["by"] == "Zoë"
        undo = {"batch_ids": [state["batches"][0]["id"]]}
        state = await (await page.post("/api/undo", json=undo, headers=ours)).json()
        assert {i["undone_by"] for i in state["batches"][0]["items"]} == {"Zoë"}


def test_settings_come_from_every_source(tmp_path, monkeypatch):
    env = tmp_path / ".env"
    env.write_text("# A comment\nHUNT_URL=https://a.com\nJR_URL='https://jr'\n")
    for name in ("HUNT_URL", "JR_URL", "HUNT_PASSWORD", "POLL_SECONDS"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("SETTINGS_SSM_PARAMETER", "hunt-scraper")
    monkeypatch.setenv("POLL_SECONDS", "30")
    monkeypatch.setattr(
        server,
        "read_ssm_parameter",
        lambda name: "HUNT_URL=https://b.com\r\nHUNT_PASSWORD=a=b\r\nPOLL_SECONDS=90",
    )
    settings = server.read_env(env)
    assert settings["HUNT_URL"] == "https://b.com"
    assert settings["JR_URL"] == "https://jr"
    assert settings["HUNT_PASSWORD"] == "a=b"
    assert settings["POLL_SECONDS"] == "30"
