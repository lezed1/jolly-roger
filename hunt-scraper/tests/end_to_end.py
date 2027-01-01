"""Tests the real Jolly Roger and scraper together. Needs compose.yaml running:

docker compose exec scraper python tests/end_to_end.py
"""

import asyncio
import hashlib
import json

import aiohttp

from hunt_scraper import dev

URL = dev.JOLLY_ROGER


async def main():
    jar = aiohttp.CookieJar(unsafe=True)
    async with aiohttp.ClientSession(cookie_jar=jar) as session:
        for _ in range(150):
            if dev.SETTINGS.exists():
                settings = json.loads(dev.SETTINGS.read_text("utf-8"))
                hunts = await dev.api_status(session, URL, settings["api_key"])
                if hunts and settings["hunt_id"] in hunts:
                    break
            await asyncio.sleep(2)
        else:
            raise SystemExit("The scraper didn't set itself up in Jolly Roger.")
        scraper = f"{URL}/scraper/{settings['hunt_id']}"

        async with session.get(f"{scraper}/") as response:
            assert response.status == 401, response.status

        # Sign in to Jolly Roger, then open the scraper like its link does
        async with session.ws_connect(f"{URL}/websocket") as ws:
            await ws.send_json({"msg": "connect", "version": "1", "support": ["1"]})
            digest = hashlib.sha256(dev.PASSWORD.encode()).hexdigest()
            login = {
                "user": {"email": dev.EMAIL},
                "password": {"digest": digest, "algorithm": "sha-256"},
            }
            token = (await dev.call(ws, "login", login))["token"]
        async with session.post(f"{scraper}/login", data={"token": token}) as response:
            assert response.status == 200, await response.text()
            assert "Hunt scraper" in await response.text()

        async def post(path, body):
            async with session.post(
                f"{scraper}/api/{path}", json=body, headers={"X-Hunt-Scraper": "1"}
            ) as response:
                assert response.status == 200, await response.text()
                return await response.json()

        async def puzzles():
            async with session.get(
                f"{URL}/api/hunts/{settings['hunt_id']}/puzzles",
                headers={"Authorization": f"Bearer {settings['api_key']}"},
            ) as response:
                return {p["title"]: p for p in (await response.json())["puzzles"]}

        state = await post("refresh", {})
        assert state["error"] is None, state["error"]
        proposed = state["plan"]["new_count"]
        assert proposed > 0, "There's nothing to add. Run this on a new database."
        before = await puzzles()
        state = await post("accept", {"plan_id": state["plan"]["id"]})
        added = await puzzles()
        assert len(added) == len(before) + proposed
        batch = state["batches"][0]
        assert batch["by"], "The history doesn't say who added these."
        for item in batch["items"]:
            assert sorted(added[item["title"]]["tags"]) == sorted(item["tags"])

        state = await post("live", {"plan_id": state["plan"]["id"]})
        assert state["mode"] == "live"
        state = await post("undo", {"batch_ids": [batch["id"]]})
        assert state["mode"] == "planning"
        assert await puzzles() == before
        print(f"Added {proposed} puzzles, went live, and undid it all.")


if __name__ == "__main__":
    asyncio.run(main())
