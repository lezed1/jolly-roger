"""Planning mode, live mode and undo.

In planning mode nothing changes in Jolly Roger until someone accepts the
proposal on the page. In live mode we add new puzzles as they appear, and go back
to planning mode, without adding anything, as soon as something is unfamiliar.

Everything we create is saved in batches, so that it can be undone.
"""

import asyncio
import json
import logging
import os
import time
import traceback
from pathlib import Path

import aiohttp

from . import parser, planner
from .client import BaseClient
from .jolly_roger import JollyRogerError
from .types import AuthError, Hunt, ParseError

log = logging.getLogger(__name__)

PLANNING = "planning"
LIVE = "live"

# How many checks in a row can fail to load a page before live mode pauses
MAX_FAILED_CHECKS = 3
# Stop creating after this many failures in a row
MAX_FAILED_CREATES = 3
# How long a create that we got no answer to might still go through
PENDING_SECONDS = 600


class UserError(Exception):
    """Something to tell the person who pressed the button."""


def empty_state() -> dict:
    return {
        "approved_rounds": {},  # slug -> name
        "round_tags": {},  # slug -> tag, where someone changed it
        "puzzle_overrides": {},  # key -> {title, tags, skip}
        "accepted": [],  # keys of issues that someone has accepted
        "known": {},  # key -> title, for every puzzle we've seen on the site
        "batches": [],  # oldest first
    }


class Engine:
    def __init__(
        self,
        client: BaseClient,
        jolly_roger,
        *,
        state_path: Path | None,
        poll_seconds: float = 60,
        max_new: int = 5,
        parser_module=parser,
    ):
        self.client = client
        self.jr = jolly_roger
        self.state_path = state_path
        self.poll_seconds = poll_seconds
        self.max_new = max_new
        self.parser = parser_module
        self.parser_mtime = self._read_parser_mtime()
        self._parser_changed = False

        # Always start in planning mode: a lot can change while we're not running
        self.mode = PLANNING
        self.pause_reasons: list[str] = []
        self.plan: dict | None = None
        self.error: str | None = None
        self.checked_at: float | None = None
        self.activity: str | None = None
        self.failed_checks = 0
        self._hunt: Hunt | None = None
        self._jr_puzzles: list[dict] = []
        self._lock = asyncio.Lock()
        self._stop = False  # set to interrupt a batch that's being added

        self.state = empty_state()
        if state_path and state_path.exists():
            self.state.update(json.loads(state_path.read_text(encoding="utf-8")))

    # Saved state

    def _save(self) -> None:
        if self.state_path is None:
            return
        self.state_path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self.state_path.with_suffix(".tmp")
        with temporary.open("w", encoding="utf-8") as file:
            json.dump(self.state, file, indent=1)
            file.flush()
            os.fsync(file.fileno())
        temporary.replace(self.state_path)

    def snapshot(self) -> dict:
        return {
            "mode": self.mode,
            "pause_reasons": self.pause_reasons,
            "plan": self.plan,
            "error": self.error,
            "checked_at": self.checked_at,
            "activity": self.activity,
            "poll_seconds": self.poll_seconds,
            "max_new": self.max_new,
            "site": self.client.root,
            "jolly_roger": self.jr.url,
            "hunt_id": self.jr.hunt_id,
            "batches": [
                {
                    **batch,
                    "items": [
                        {**i, "jr_url": i["id"] and self.jr.puzzle_url(i["id"])}
                        for i in batch["items"]
                    ],
                }
                for batch in reversed(self.state["batches"])
            ],
        }

    # Reading the site

    def _read_parser_mtime(self):
        return os.stat(self.parser.__file__).st_mtime_ns

    async def _check(self) -> None:
        """Reads the site and Jolly Roger, and works out a new plan."""
        self.activity = "Reading the hunt site"
        try:
            mtime = self._read_parser_mtime()
            if mtime != self.parser_mtime:
                self.parser_mtime = mtime
                self._parser_changed = True
            if self._parser_changed:
                # Stays set if this fails, so that we never fall back to the old
                # version without saying so. importlib.reload can miss quick edits.
                file = Path(self.parser.__file__)
                code = compile(file.read_text(encoding="utf-8"), file, "exec")
                exec(code, self.parser.__dict__)  # noqa: S102
                self._parser_changed = False
            self.client.site = self.parser
            hunt = await self.parser.parse(self.client)
            if not hunt.puzzles and not hunt.rounds:
                raise ParseError("The parser found no rounds and no puzzles.")
            self._jr_puzzles = await self.jr.list_puzzles()
            self._hunt = hunt
            self._settle_pending()
            self._replan()
            self.error = None
            self.failed_checks = 0
        except (aiohttp.ClientError, TimeoutError, JollyRogerError) as error:
            self.failed_checks += 1
            self.error = str(error) or type(error).__name__
            self.plan = None
        except (ParseError, AuthError) as error:
            self.failed_checks = MAX_FAILED_CHECKS
            self.error = str(error)
            self.plan = None
        except Exception:  # noqa: BLE001 - probably a mistake in an edited parser
            self.failed_checks = MAX_FAILED_CHECKS
            self.error = traceback.format_exc(limit=-4)
            self.plan = None
        finally:
            self.checked_at = time.time()
            self.activity = None

    def _replan(self) -> None:
        self.plan = planner.build_plan(
            self._hunt, self._jr_puzzles, self.state, self.client.root
        )

    def _settle_pending(self) -> None:
        """Finds out what became of puzzles we never got an answer about.

        That's when a request timed out, or we stopped halfway through a batch.
        """
        by_link = {
            planner.canonical_link(p["url"]): p["_id"]
            for p in self._jr_puzzles
            if p.get("url")
        }
        changed = False
        for batch in self.state["batches"]:
            for item in batch["items"]:
                if item["status"] == "pending":
                    item["id"] = by_link.get(item["key"])
                    if item["id"]:
                        item["status"] = "created"
                    elif time.time() - batch["at"] > PENDING_SECONDS:
                        item["status"] = "failed"
                    changed = True
        if changed:
            self._save()

    def _pause(self, reasons: list[str]) -> None:
        log.warning("Pausing: %s", " ".join(reasons))
        self.mode = PLANNING
        self.pause_reasons = reasons

    # Changing Jolly Roger

    async def _create(
        self, plan: dict, source: str, by: str | None = None
    ) -> dict | None:
        puzzles = planner.new_puzzles(plan)
        if not puzzles:
            return None
        batch = {
            "id": f"{int(time.time() * 1000)}",
            "at": time.time(),
            "source": source,
            "by": by,
            "rounds": [r["slug"] for r in plan["rounds"] if r["is_new"] and r["slug"]],
            "items": [],
        }
        self.state["batches"].append(batch)
        failures = 0
        self._stop = False
        try:
            for number, puzzle in enumerate(puzzles, 1):
                if self._stop:
                    break
                self.activity = f"Adding puzzle {number} of {len(puzzles)}"
                item = {
                    "key": puzzle["key"],
                    "title": puzzle["title"],
                    "tags": puzzle["tags"],
                    "id": None,
                    "status": "pending",
                }
                batch["items"].append(item)
                # Saved before we ask, so that we can undo it whatever happens
                self._save()
                try:
                    item["id"] = await self.jr.create_puzzle(
                        title=puzzle["title"], url=puzzle["link"], tags=puzzle["tags"]
                    )
                    item["status"] = "created"
                    failures = 0
                except JollyRogerError as error:
                    item["error"] = str(error)
                    if error.status == 409:
                        # Someone else added it since we looked. Not ours to undo.
                        item["status"] = "already there"
                        continue
                    if error.status is not None and error.status < 500:
                        item["status"] = "failed"
                    failures += 1
                    if failures >= MAX_FAILED_CREATES:
                        break
        finally:
            self.activity = None
            self._save()
        return batch

    def _approve(self, plan: dict) -> None:
        """Remembers what someone has looked at, so that live mode won't ask."""
        for round_ in plan["rounds"]:
            if round_["slug"]:
                self.state["approved_rounds"][round_["slug"]] = round_["name"]
        accepted = set(self.state["accepted"]) | {i["key"] for i in plan["issues"]}
        self.state["accepted"] = sorted(accepted)
        self._remember(plan, replace=True)

    def _remember(self, plan: dict, *, replace=False) -> None:
        seen = {
            p["key"]: p["title"]
            for r in plan["rounds"]
            for p in r["puzzles"]
            if p["status"] != planner.LOCKED
        }
        self.state["known"] = seen if replace else {**self.state["known"], **seen}
        self._save()

    def _reviewed_plan(self, plan_id: str) -> dict:
        if self.plan is None:
            raise UserError("There's no proposal to accept. Check the site again.")
        if self.plan["id"] != plan_id:
            raise UserError("The proposal has changed. Have another look at it.")
        return self.plan

    # What the page's buttons do

    async def refresh(self) -> None:
        async with self._lock:
            await self._check()
            if self.mode == LIVE:
                await self._live_step()

    async def accept(self, plan_id: str, by: str | None = None) -> None:
        """Creates exactly the puzzles in the proposal that the person saw."""
        async with self._lock:
            plan = self._reviewed_plan(plan_id)
            await self._create(plan, "accepted", by)
            self._approve(plan)
            self.pause_reasons = []
            await self._check()

    async def go_live(self, plan_id: str) -> None:
        async with self._lock:
            plan = self._reviewed_plan(plan_id)
            if plan["new_count"]:
                raise UserError("Add or uncheck the new puzzles before going live.")
            self._approve(plan)
            self._replan()
            self.pause_reasons = []
            self.failed_checks = 0
            self.mode = LIVE

    async def pause(self) -> None:
        # Takes effect right away: a batch stops after the puzzle it's adding
        self._stop = True
        self.mode = PLANNING
        self.pause_reasons = []

    async def undo(self, batch_ids: list[str], by: str | None = None) -> dict:
        """Deletes what these batches created, and goes back to planning mode.

        Leaves puzzles that have an answer, since people have worked on them.
        """
        self._stop = True
        self.mode = PLANNING
        async with self._lock:
            self.pause_reasons = []
            counts = {"deleted": 0, "kept": 0, "failed": 0}
            try:
                self._jr_puzzles = await self.jr.list_puzzles()
                self._settle_pending()
                current = {p["_id"]: p for p in self._jr_puzzles}
                batches = [b for b in self.state["batches"] if b["id"] in batch_ids]
                items = [
                    i
                    for batch in reversed(batches)
                    for i in reversed(batch["items"])
                    if i["status"] in ("created", "kept")
                ]
                for number, item in enumerate(items, 1):
                    self.activity = f"Removing puzzle {number} of {len(items)}"
                    if current.get(item["id"], {}).get("answers"):
                        item["status"] = "kept"
                        counts["kept"] += 1
                        continue
                    try:
                        await self.jr.delete_puzzle(item["id"])
                    except JollyRogerError as error:
                        if error.status != 404:  # 404: someone else deleted it
                            item["error"] = str(error)
                            counts["failed"] += 1
                            continue
                    item["status"] = "undone"
                    item["undone_by"] = by
                    item.pop("error", None)
                    counts["deleted"] += 1
                    self._save()
                # A round that we had to undo needs another look
                for batch in batches:
                    for slug in batch["rounds"]:
                        self.state["approved_rounds"].pop(slug, None)
            except JollyRogerError as error:
                raise UserError(f"Nothing was undone. {error}") from error
            finally:
                self.activity = None
                self._save()
            await self._check()
            return counts

    async def set_round_tag(self, slug: str, tag: str) -> None:
        async with self._lock:
            tag = tag.strip().removeprefix("group:").strip()
            if tag and tag != slug:
                self.state["round_tags"][slug] = tag
            else:
                self.state["round_tags"].pop(slug, None)
            self._edited()

    async def set_puzzle(self, key: str, changes: dict) -> None:
        """`changes` can have title, tags and skip. None goes back to the default."""
        async with self._lock:
            override = self.state["puzzle_overrides"].setdefault(key, {})
            for name, value in changes.items():
                if value is None:
                    override.pop(name, None)
                else:
                    override[name] = value
            if not override:
                del self.state["puzzle_overrides"][key]
            self._edited()

    def _edited(self) -> None:
        self._save()
        if self._hunt is not None and self.error is None:
            self._replan()

    # Live mode

    async def _live_step(self) -> None:
        """Applies the latest check, or pauses. Call with the lock held."""
        if self.error is not None:
            if self.failed_checks >= MAX_FAILED_CHECKS:
                self._pause(["Couldn't read the puzzles. See the error below."])
            return
        reasons = planner.pause_reasons(self.plan, self.max_new)
        if reasons:
            self._pause(reasons)
            return
        batch = await self._create(self.plan, "live")
        self._remember(self.plan)
        if batch:
            await self._check()
            problems = [
                f"Couldn't add “{i['title']}”: {i.get('error', 'no answer')}"
                for i in batch["items"]
                if i["status"] in ("failed", "pending")
            ]
            if problems:
                self._pause(problems)

    async def run(self) -> None:
        """Checks the site on a timer when live, and whenever the parser changes."""
        await self.refresh()
        while True:
            await asyncio.sleep(min(1, self.poll_seconds))
            try:
                if self._read_parser_mtime() != self.parser_mtime:
                    if self.mode == LIVE:
                        self._pause(["parser.py changed, so check its results."])
                    await self.refresh()
                elif (
                    self.mode == LIVE
                    and time.time() - (self.checked_at or 0) >= self.poll_seconds
                ):
                    await self.refresh()
            except Exception:
                log.exception("Unexpected error")
                self._pause(["Something went wrong. See the terminal for details."])

    async def close(self) -> None:
        await self.client.close()
        await self.jr.close()
