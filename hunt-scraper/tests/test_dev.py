"""Setting up a local Jolly Roger, against a stand-in for it."""

import hashlib
import json

import aiohttp
import pytest
from aiohttp import web
from aiohttp.test_utils import TestServer

from hunt_scraper import dev


@pytest.fixture
async def jolly_roger():
    """Answers API requests and Meteor methods, following the real ones' rules."""
    users, hunts, keys, calls = {}, [], set(), []

    async def api(request):
        auth = request.headers.get("Authorization")
        if not auth:
            return web.Response(status=401)
        if auth.removeprefix("Bearer ") not in keys:
            return web.Response(status=403)
        return web.json_response({"hunts": [{"_id": h, "name": h} for h in hunts]})

    async def websocket(request):
        ws = web.WebSocketResponse()
        await ws.prepare(request)
        signed_in = False
        async for message in ws:
            data = json.loads(message.data)
            if data["msg"] == "connect":
                await ws.send_json({"msg": "connected", "session": "s"})
                await ws.send_json({"msg": "ping"})
            if data["msg"] == "sub":
                await ws.send_json(
                    {
                        "msg": "added",
                        "collection": "jr_api_keys",
                        "id": "key-id",
                        "fields": {"key": "key"},
                    }
                )
                await ws.send_json({"msg": "ready", "subs": [data["id"]]})
            if data["msg"] != "method":
                continue
            method, params = data["method"], data["params"]
            calls.append(method)
            reply = {"msg": "result", "id": data["id"]}
            forbidden = {"error": 403, "reason": "No"}
            if method == "Users.methods.provisionFirst":
                if users:
                    reply["error"] = forbidden
                else:
                    password = params[0]["password"].encode()
                    users[params[0]["email"]] = hashlib.sha256(password).hexdigest()
            elif method == "login":
                email = params[0]["user"]["email"]
                if users.get(email) == params[0]["password"]["digest"]:
                    signed_in = True
                    reply["result"] = {"id": "u", "token": "t"}
                else:
                    reply["error"] = forbidden
            elif not signed_in:
                reply["error"] = forbidden
            elif method == "Hunts.methods.create":
                hunts.append(f"hunt{len(hunts) + 1}")
                reply["result"] = hunts[-1]
            elif method == "APIKeys.method.create":
                keys.add("key")
                reply["result"] = "key-id"
            await ws.send_json(reply)
        return ws

    app = web.Application()
    app.add_routes([web.get("/api/hunts", api), web.get("/websocket", websocket)])
    async with TestServer(app) as server:
        server.users, server.hunts, server.calls = users, hunts, calls
        server.url = str(server.make_url("")).rstrip("/")
        yield server


async def test_sets_up_once(jolly_roger):
    async with aiohttp.ClientSession() as session:
        made = await dev.set_up(session, jolly_roger.url, {}, "https://x.com")
        assert made == {"api_key": "key", "hunt_id": "hunt1"}
        before = len(jolly_roger.calls)
        assert await dev.set_up(session, jolly_roger.url, made, "https://x.com") == made
        assert len(jolly_roger.calls) == before


async def test_sets_up_again_after_a_reset(jolly_roger):
    async with aiohttp.ClientSession() as session:
        old = {"api_key": "old", "hunt_id": "gone"}
        made = await dev.set_up(session, jolly_roger.url, old, "https://x.com")
        assert made["hunt_id"] == "hunt1"
        jolly_roger.hunts.clear()  # only the hunt is gone, not the user
        assert (await dev.set_up(session, jolly_roger.url, made, "https://x.com"))[
            "hunt_id"
        ] == "hunt1"


async def test_explains_when_the_database_is_someone_elses(jolly_roger):
    jolly_roger.users["someone@example.com"] = "x"
    async with aiohttp.ClientSession() as session:
        with pytest.raises(dev.SetupError, match="down --volumes"):
            await dev.set_up(session, jolly_roger.url, {}, "https://x.com")
