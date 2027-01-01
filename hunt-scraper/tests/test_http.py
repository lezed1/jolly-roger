"""The real clients and server, against stand-ins for both sites."""

import pytest
from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

from hunt_scraper import parser, server
from hunt_scraper.client import SiteClient
from hunt_scraper.jolly_roger import JollyRoger, JollyRogerError, TakenOverError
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


@pytest.fixture
async def jolly_roger():
    """Stands in for Jolly Roger's API, and for its proxy's headers."""
    puzzles, keys, states = {}, [], {}

    async def load(request):
        body = await request.json()
        if body["token"] != "token":
            raise web.HTTPForbidden
        saved = states.setdefault(request.match_info["hunt"], {"state": None})
        saved["writer"] = body["writer"]
        return web.json_response(
            {"state": saved["state"], "pauseReasons": saved.get("reasons")}
        )

    async def save(request):
        body = await request.json()
        saved = states.get(request.match_info["hunt"])
        if body["token"] != "token" or not saved or saved["writer"] != body["writer"]:
            raise web.HTTPConflict
        saved["state"] = body["state"]
        return web.json_response({})

    async def status(request):
        body = await request.json()
        saved = states[request.match_info["hunt"]]
        if body["token"] != "token" or saved["writer"] != body["writer"]:
            raise web.HTTPConflict
        saved["reasons"] = body["status"].get("reasons")
        return web.json_response({})

    async def handler(request):
        keys.append(request.headers["Authorization"])
        if request.method == "GET":
            return web.json_response({"puzzles": list(puzzles.values())})
        if request.method == "POST":
            body = await request.json()
            new = f"p{len(keys)}"
            fields = ("title", "url", "tags")
            puzzles[new] = {"_id": new, "answers": []} | {k: body[k] for k in fields}
            return web.json_response({"id": new})
        puzzles.pop(request.match_info["id"])
        return web.json_response({})

    app = web.Application()
    app.router.add_post("/api/hunts/{hunt}/scraperState/load", load)
    app.router.add_put("/api/hunts/{hunt}/scraperState", save)
    app.router.add_put("/api/hunts/{hunt}/scraperState/status", status)
    app.router.add_route("*", "/api/hunts/hunt1/puzzles", handler)
    app.router.add_route("*", "/api/hunts/hunt1/puzzles/{id}", handler)
    async with TestServer(app) as server_:
        server_.puzzles, server_.keys, server_.states = puzzles, keys, states

        def headers(hunt="hunt1", key="key1", **extra):
            return {
                "X-Hunt-Scraper": "1",
                "X-Jolly-Roger-Url": str(server_.make_url("/")),
                "X-Jolly-Roger-Api-Key": key,
                "X-Jolly-Roger-Hunt": hunt,
                "X-Jolly-Roger-State-Token": "token",
                "X-Jolly-Roger-User": "Zo%C3%AB",
                **extra,
            }

        server_.headers_for = headers
        yield server_


@pytest.fixture
async def open_page():
    pages = []

    async def make(**defaults):
        defaults = server.defaults_from({}) | defaults
        page = TestClient(TestServer(make_app(server.Scrapers(defaults))))
        await page.start_server()
        pages.append(page)

        async def post(path, headers, **body):
            response = await page.post(f"/api/{path}", json=body, headers=headers)
            return await response.json()

        page.press = post
        return page

    yield make
    for page in pages:
        await page.close()


SAVED = {"url": "https://x.com", "saved_pages": str(FIXTURES / "early")}


async def test_jolly_roger_configures_it(jolly_roger, open_page):
    page = await open_page(**SAVED)
    zoe = jolly_roger.headers_for()
    state = await page.press("refresh", zoe)
    state = await page.press("accept", zoe, plan_id=state["plan"]["id"])
    assert len(jolly_roger.puzzles) == 7
    batch = state["batches"][0]
    assert batch["by"] == "Zoë"
    assert batch["items"][0]["jr_url"].endswith("/hunts/hunt1/puzzles/p3")
    stale = await page.press("accept", zoe, plan_id="old")
    assert "changed" in stale["error"]

    # What someone else does is done with their key
    sam = jolly_roger.headers_for(key="key2")
    state = await page.press("undo", sam, batch_ids=[batch["id"]])
    assert state["result"]["deleted"] == 7
    assert jolly_roger.puzzles == {}
    assert jolly_roger.keys[-1] == "Bearer key2"


async def test_remembers_after_moving_to_a_new_server(jolly_roger, open_page):
    old, new = await open_page(**SAVED), await open_page(**SAVED)
    zoe = jolly_roger.headers_for()
    state = await old.press("refresh", zoe)
    await old.press("accept", zoe, plan_id=state["plan"]["id"])

    state = await new.press("refresh", zoe)
    batch = state["batches"][0]
    assert len(batch["items"]) == 7
    # The old one can't save over what the new one has
    refused = await old.press("round", zoe, slug="scrapyard", tag="yard")
    assert "taken over" in refused["error"]
    state = await new.press("undo", zoe, batch_ids=[batch["id"]])
    assert state["result"]["deleted"] == 7


async def test_needs_the_token_for_its_state(jolly_roger, open_page):
    page = await open_page(**SAVED)
    headers = jolly_roger.headers_for(**{"X-Jolly-Roger-State-Token": "wrong"})
    state = await page.press("refresh", headers)
    assert "403" in state["error"]
    assert state["plan"] is None


async def test_a_conflict_means_that_it_was_taken_over(jolly_roger):
    url = str(jolly_roger.make_url("/"))
    old, new = (JollyRoger(url, "key", "hunt1", "token") for _ in range(2))
    assert await old.load_state() == ({}, None)
    await old.save_state({"a": 1})
    assert await new.load_state() == ({"a": 1}, None)
    with pytest.raises(TakenOverError):
        await old.save_state({"a": 2})
    assert await new.load_state() == ({"a": 1}, None)
    await old.close()
    await new.close()


async def test_can_use_another_address_than_people_do(jolly_roger):
    api_url = str(jolly_roger.make_url("")).rstrip("/")
    jr = JollyRoger("https://public.example.com", "key", "hunt1", api_url=api_url)
    assert await jr.list_puzzles() == []
    assert jr.puzzle_url("p1").startswith("https://public.example.com/hunts/")
    await jr.close()


async def test_keeps_warning_after_a_restart(jolly_roger, open_page):
    zoe = jolly_roger.headers_for()
    page = await open_page(**SAVED)
    state = await page.press("refresh", zoe)
    state = await page.press("accept", zoe, plan_id=state["plan"]["id"])
    state = await page.press("live", zoe, plan_id=state["plan"]["id"])
    await page.close()
    assert jolly_roger.states["hunt1"]["reasons"] == ["The scraper restarted."]

    page = await open_page(**SAVED)
    state = await page.press("refresh", zoe)
    assert state["alerting"]
    assert state["pause_reasons"] == ["The scraper restarted."]
    state = await page.press("leave_off", zoe)
    assert not state["alerting"]
    assert state["pause_reasons"] == []


async def test_hunts_are_separate(jolly_roger, open_page):
    page = await open_page(**SAVED)
    first = await page.press("refresh", jolly_roger.headers_for())
    first = await page.press(
        "accept", jolly_roger.headers_for(), plan_id=first["plan"]["id"]
    )
    other = await page.press("refresh", jolly_roger.headers_for(hunt="hunt2"))
    assert other["batches"] == []
    assert first["batches"] != []


async def test_opened_directly_it_cannot_touch_jolly_roger(jolly_roger, open_page):
    page = await open_page(**SAVED)
    ours = {"X-Hunt-Scraper": "1"}
    state = await page.press("refresh", ours)
    state = await page.press("accept", ours, plan_id=state["plan"]["id"])
    assert state["jolly_roger"] is None
    assert len(state["batches"][0]["items"]) == 7
    assert jolly_roger.keys == []


async def test_keeps_other_websites_out(open_page):
    page = await open_page(**SAVED)
    assert (await page.get("/")).status == 200
    # Another website can't add this header without our permission
    assert (await page.post("/api/refresh", json={})).status == 403
    evil = {"Host": "evil.example"}
    assert (await page.get("/api/state", headers=evil)).status == 403


async def test_entering_the_login(jolly_roger, open_page, hunt_site):
    page = await open_page()
    site = f"http://localhost:{hunt_site.port}"
    zoe = jolly_roger.headers_for(**{"X-Jolly-Roger-Hunt-Site": site})
    state = await page.press("refresh", zoe)
    # It knows the address from Jolly Roger, but not the login
    assert state["settings"]["url"] == site
    assert state["settings"]["needed"]

    login = {"url": site, "username": "team", "post_hunt_mode": True}
    state = await page.press("settings", zoe, **login, password="wrong")
    assert "didn't accept" in state["error"]
    state = await page.press("settings", zoe, **login, password="right")
    assert state["error"] is None
    assert state["plan"]["new_count"] == 7
    assert not state["settings"]["needed"]
    assert "right" not in str(state)

    # Leaving the password empty keeps it
    login["post_hunt_mode"] = False
    state = await page.press("settings", zoe, **login, password="")
    assert state["plan"]["new_count"] == 14

    # A new server knows it too
    replacement = await open_page()
    state = await replacement.press("refresh", zoe)
    assert state["plan"]["new_count"] == 14
    page = replacement

    # A new site doesn't get the old one's password
    elsewhere = {"X-Jolly-Roger-Hunt-Site": "https://elsewhere.example.com"}
    zoe = jolly_roger.headers_for(**elsewhere)
    state = await (await page.get("/api/state", headers=zoe)).json()
    assert state["settings"]["url"] == "https://elsewhere.example.com"
    assert state["settings"]["needed"]
    assert not state["settings"]["has_password"]


async def test_rejects_odd_addresses(jolly_roger, open_page):
    page = await open_page()
    zoe = jolly_roger.headers_for()
    state = await page.press("settings", zoe, url="file:///etc/passwd", username="")
    assert "address" in state["error"]


def test_settings_from_env(tmp_path, monkeypatch):
    env = tmp_path / ".env"
    env.write_text("# A comment\nHUNT_URL='https://a.com'\nHUNT_PASSWORD=a=b\n")
    for name in ("HUNT_URL", "HUNT_PASSWORD"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("HUNT_USERNAME", "team")
    defaults = server.defaults_from(server.read_env(env))
    assert defaults["login_host"] == "a.com"
    assert (defaults["username"], defaults["password"]) == ("team", "a=b")
