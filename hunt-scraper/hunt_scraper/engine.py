"""Planning mode, live mode and undo.

In planning mode nothing changes in Jolly Roger until someone accepts the
proposal on the page. In live mode we add new puzzles as they appear, and go back
to planning mode, without adding anything, as soon as something is unfamiliar.

Everything we create is saved in batches, so that it can be undone. What we need
to remember is kept in Jolly Roger, so that it survives replacing the server.

Jolly Roger tells operators when live mode stops without anyone turning it off, so
we report whenever that changes.
"""

import asyncio
import logging
import os
import time
import traceback
from collections.abc import Callable
from pathlib import Path
from urllib.parse import urlsplit

import aiohttp

from . import parser, planner
from .client import BaseClient
from .jolly_roger import JollyRogerError, TakenOverError
from .types import AuthError, Hunt, ParseError

log = logging.getLogger(__name__)

PLANNING = "planning"
LIVE = "live"

# How many checks in a row can fail to load a page before live mode pauses
MAX_FAILED_CHECKS = 3
# Stop creating after this many failures in a row
MAX_FAILED_CREATES = 3
# How many puzzles to add at the same time
CONCURRENT_CREATES = 5
# How long a create that we got no answer to might still go through
PENDING_SECONDS = 600
# How long to wait before trying again to tell Jolly Roger about live mode
REPORT_RETRY_SECONDS = 10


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
        "settings": {},  # what someone entered: url, username and so on
    }


class Engine:
    def __init__(
        self,
        make_client: Callable[[dict], BaseClient],
        jolly_roger,
        *,
        defaults: dict | None = None,
        poll_seconds: float = 60,
        max_new: int = 5,
        parser_module=parser,
    ):
        self._make_client = make_client
        self._defaults = defaults or {}
        self._hunt_site = None  # what Jolly Roger says it is
        self._client: BaseClient | None = None
        self.jr = jolly_roger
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
        self._root = ""
        self._jr_puzzles: list[dict] = []
        self._lock = asyncio.Lock()
        self._stop = False  # set to interrupt a batch that's being added

        self.state = empty_state()
        self._loaded = False
        self._unsaved = False

        # Whether Jolly Roger is telling people that live mode is paused
        self.alerting = False
        self._unreported: dict | None = None
        self._report_lock = asyncio.Lock()
        self._reported_at = 0.0
        self._reports: set[asyncio.Task] = set()

    # Telling people about live mode

    def _report(self, mode: str, reasons: list[str] | None = None) -> None:
        """Tells Jolly Roger whether live mode is on. Doesn't wait, or fail."""
        status: dict = {"mode": mode}
        if reasons is not None:
            status["reasons"] = reasons
        self.alerting = mode == "paused"
        self._unreported = status
        task = asyncio.ensure_future(self._send_report())
        self._reports.add(task)
        task.add_done_callback(self._reports.discard)

    async def _send_report(self) -> None:
        async with self._report_lock:
            status = self._unreported
            if status is None:
                return
            self._reported_at = time.monotonic()
            try:
                if self._loaded:  # if not, another scraper has taken over
                    await self.jr.report_status(status)
            except TakenOverError:
                pass
            except JollyRogerError as error:
                log.warning("Couldn't report that live mode is %s: %s", status, error)
                return  # run() tries again
            if self._unreported is status:
                self._unreported = None

    # Saved state

    async def _load(self) -> None:
        """Gets our saved state, unless we have it. Call with the lock held.

        Nothing may use or change the state before this, or we'd lose what's saved.
        """
        if self._loaded:
            return
        saved, paused_for = await self.jr.load_state()
        self._forget_client()  # the login may be different
        self.state = {**empty_state(), **saved}
        self._loaded = True
        self._unsaved = False
        self._unreported = None
        self.alerting = paused_for is not None
        self.pause_reasons = paused_for or []

    async def _save(self) -> None:
        self._unsaved = True
        try:
            await self.jr.save_state(self.state)
        except TakenOverError as error:
            # What we have is out of date. Loading it again would take over from
            # the other one, so leave that until someone uses this one.
            self._loaded = False
            self._pause([str(error)])
            raise
        self._unsaved = False

    async def _try_to_save(self) -> None:
        """For when there's no turning back. The next check tries again."""
        try:
            await self._save()
        except JollyRogerError as error:
            log.warning("Couldn't save: %s", error)

    def snapshot(self) -> dict:
        return {
            "mode": self.mode,
            "pause_reasons": self.pause_reasons,
            "alerting": self.alerting,
            "plan": self.plan,
            "error": self.error,
            "checked_at": self.checked_at,
            "activity": self.activity,
            "poll_seconds": self.poll_seconds,
            "max_new": self.max_new,
            "settings": {
                "url": self.settings["url"],
                "username": self.settings["username"],
                "has_password": bool(self.settings["password"]),
                "post_hunt_mode": self.settings["post_hunt_mode"],
                "needed": self._loaded and not self.settings["ready"],
            },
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

    # Settings

    @property
    def settings(self) -> dict:
        saved = self.state["settings"]
        url = saved.get("url") or self._hunt_site or self._defaults.get("url") or ""
        # A login only goes to the site that it was entered for
        host = urlsplit(url).netloc
        login = {}
        for source in (saved, self._defaults):
            if source.get("password") and host == source.get("login_host"):
                login = source
                break
        saved_pages = self._defaults.get("saved_pages")
        return {
            "url": url,
            "username": login.get("username", ""),
            "password": login.get("password", ""),
            "post_hunt_mode": saved.get(
                "post_hunt_mode", self._defaults.get("post_hunt_mode", False)
            ),
            "saved_pages": saved_pages,
            "ready": bool(url and (login or saved_pages)),
        }

    def connect(
        self, *, url: str, api_key: str, state_token: str, hunt_site: str | None
    ) -> None:
        """Takes what Jolly Roger tells us each time that it passes on a request."""
        self.jr.url = url.rstrip("/")
        self.jr.api_key = api_key
        self.jr.state_token = state_token
        before = self.settings["url"]
        self._hunt_site = hunt_site
        if self.settings["url"] != before and self._client is not None:
            self._forget_client()
            if self.mode == LIVE:
                self._pause(["The hunt's homepage in Jolly Roger has changed."])

    async def set_settings(self, changes: dict) -> None:
        url = changes["url"].strip()
        if url and "://" not in url:
            url = f"https://{url}"
        parts = urlsplit(url)
        if parts.scheme not in ("http", "https") or not parts.netloc:
            raise UserError("That isn't the address of a website.")
        self._stop = True
        self._leave_live(f"{changes.get('by') or 'Someone'} changed the settings.")
        async with self._lock:
            await self._load()
            self.pause_reasons = []
            current = self.settings
            saved = self.state["settings"]
            password = changes.get("password")
            if not password and urlsplit(current["url"]).netloc == parts.netloc:
                password = current["password"]
            saved.update(
                # Keep following Jolly Roger unless this is something else
                url=None if url == self._hunt_site else url,
                username=changes["username"].strip(),
                password=password,
                login_host=parts.netloc,
                post_hunt_mode=bool(changes.get("post_hunt_mode")),
            )
            self._forget_client()
            await self._save()
            await self._check()

    def _forget_client(self) -> None:
        old, self._client = self._client, None
        if old is not None:
            task = asyncio.ensure_future(old.close())
            task.add_done_callback(lambda t: t.exception())
        self._hunt = None
        self.plan = None
        self.checked_at = None  # so that we check again soon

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
            await self._load()
            if self._unsaved:
                await self._save()
            settings = self.settings
            if not settings["ready"]:
                raise AuthError("Enter your team's login for the hunt site.")
            if self._client is None:
                self._client = self._make_client(settings)
            client = self._client
            client.site = self.parser
            hunt = await self.parser.parse(client)
            if not hunt.puzzles and not hunt.rounds:
                raise ParseError("The parser found no rounds and no puzzles.")
            self._jr_puzzles = await self.jr.list_puzzles()
            if self._client is not client:
                raise ParseError("The hunt site's address just changed.")
            self._hunt, self._root = hunt, client.root
            await self._settle_pending()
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
            self._hunt, self._jr_puzzles, self.state, self._root
        )

    async def _settle_pending(self) -> None:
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
            await self._save()

    def _pause(self, reasons: list[str]) -> None:
        log.warning("Pausing: %s", " ".join(reasons))
        if self.mode == LIVE:
            self._report("paused", reasons)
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
        for puzzle in puzzles:
            batch["items"].append(
                {
                    "key": puzzle["key"],
                    "title": puzzle["title"],
                    "tags": puzzle["tags"],
                    "id": None,
                    "status": "pending",
                }
            )
        self._stop = False
        try:
            # Saved before we ask, so that we can undo it whatever happens
            try:
                await self._save()
            except JollyRogerError as error:
                for item in batch["items"]:
                    item.update(status="failed", error=str(error))
                return batch
            await self._create_all(puzzles, batch["items"])
            # The ones that we never asked for
            batch["items"] = [i for i in batch["items"] if "asked" in i]
            for item in batch["items"]:
                del item["asked"]
        finally:
            self.activity = None
            await self._try_to_save()
        return batch

    async def _create_all(self, puzzles: list[dict], items: list[dict]) -> None:
        """Adds puzzles, a few at a time, since making their spreadsheets is slow."""
        queue = list(zip(puzzles, items, strict=True))
        done = failures = 0

        async def worker():
            nonlocal done, failures
            while queue and not self._stop and failures < MAX_FAILED_CREATES:
                puzzle, item = queue.pop(0)
                item["asked"] = True
                self.activity = f"Adding puzzles: {done} of {len(puzzles)} done"
                started = time.monotonic()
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
                    else:
                        if error.status is not None and error.status < 500:
                            item["status"] = "failed"
                        failures += 1
                done += 1
                log.info(
                    "Adding %s: %s after %.1f s",
                    puzzle["key"],
                    item["status"],
                    time.monotonic() - started,
                )

        started = time.monotonic()
        async with asyncio.TaskGroup() as group:
            for _ in range(CONCURRENT_CREATES):
                group.create_task(worker())
        log.info("Added %d puzzles in %.1f s", done, time.monotonic() - started)

    async def _approve(self, plan: dict) -> None:
        """Remembers what someone has looked at, so that live mode won't ask."""
        for round_ in plan["rounds"]:
            if round_["slug"]:
                self.state["approved_rounds"][round_["slug"]] = round_["name"]
        accepted = set(self.state["accepted"]) | {i["key"] for i in plan["issues"]}
        self.state["accepted"] = sorted(accepted)
        await self._remember(plan, replace=True)

    async def _remember(self, plan: dict, *, replace=False) -> None:
        seen = {
            p["key"]: p["title"]
            for r in plan["rounds"]
            for p in r["puzzles"]
            if p["status"] != planner.LOCKED
        }
        known = seen if replace else {**self.state["known"], **seen}
        if known != self.state["known"] or replace:
            self.state["known"] = known
            await self._save()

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
            await self._approve(plan)
            self.pause_reasons = []
            await self._check()

    async def go_live(self, plan_id: str) -> None:
        async with self._lock:
            plan = self._reviewed_plan(plan_id)
            if plan["new_count"]:
                raise UserError("Add or uncheck the new puzzles before going live.")
            await self._approve(plan)
            self._replan()
            self.pause_reasons = []
            self.failed_checks = 0
            self.mode = LIVE
            self._report("live")

    async def pause(self) -> None:
        # Takes effect right away: a batch stops after the puzzles it's adding
        self._stop = True
        if self.mode == LIVE:
            self._report("off")
        self.mode = PLANNING
        self.pause_reasons = []

    async def leave_off(self) -> None:
        """Stops telling people that live mode is paused."""
        async with self._lock:
            await self._load()
            if self.mode != LIVE:
                self.pause_reasons = []
                self._report("off")

    def _leave_live(self, reason: str) -> None:
        """For when what someone does turns live mode off, which others may not
        expect. They know why, so this doesn't show them the reason."""
        if self.mode == LIVE:
            self._report("paused", [reason])
        self.mode = PLANNING

    async def undo(self, batch_ids: list[str], by: str | None = None) -> dict:
        """Deletes what these batches created, and goes back to planning mode.

        Leaves puzzles that have an answer, since people have worked on them.
        """
        self._stop = True
        self._leave_live(f"{by or 'Someone'} undid some puzzles.")
        async with self._lock:
            self.pause_reasons = []
            counts = {"deleted": 0, "kept": 0, "failed": 0}
            try:
                await self._load()
                self._jr_puzzles = await self.jr.list_puzzles()
                await self._settle_pending()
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
                    await self._try_to_save()
                # A round that we had to undo needs another look
                for batch in batches:
                    for slug in batch["rounds"]:
                        self.state["approved_rounds"].pop(slug, None)
            except JollyRogerError as error:
                raise UserError(f"Nothing was undone. {error}") from error
            finally:
                self.activity = None
            await self._try_to_save()
            await self._check()
            return counts

    async def set_round_tag(self, slug: str, tag: str) -> None:
        async with self._lock:
            await self._load()
            tag = tag.strip().removeprefix("group:").strip()
            if tag and tag != slug:
                self.state["round_tags"][slug] = tag
            else:
                self.state["round_tags"].pop(slug, None)
            await self._edited()

    async def set_puzzle(self, key: str, changes: dict) -> None:
        """`changes` can have title, tags and skip. None goes back to the default."""
        async with self._lock:
            await self._load()
            override = self.state["puzzle_overrides"].setdefault(key, {})
            for name, value in changes.items():
                if value is None:
                    override.pop(name, None)
                else:
                    override[name] = value
            if not override:
                del self.state["puzzle_overrides"][key]
            await self._edited()

    async def _edited(self) -> None:
        await self._save()
        if self._hunt is not None and self.error is None:
            self._replan()

    # Live mode

    async def _live_step(self) -> None:
        """Applies the latest check, or pauses. Call with the lock held."""
        if self.error is not None:
            if self.failed_checks >= MAX_FAILED_CHECKS:
                # The last line has the message, if it's a traceback
                problem = self.error.strip().splitlines()[-1]
                self._pause([f"Couldn't read the puzzles: {problem}"])
            return
        reasons = planner.pause_reasons(self.plan, self.max_new)
        if reasons:
            self._pause(reasons)
            return
        batch = await self._create(self.plan, "live")
        try:
            await self._remember(self.plan)
        except JollyRogerError as error:
            self._pause([str(error)])
            return
        if batch:
            await self._check()
            problems = [
                f"Couldn't add “{i['title']}”: {i.get('error', 'no answer')}"
                for i in batch["items"]
                if i["status"] in ("failed", "pending")
            ]
            if problems:
                self._pause(problems)
                return
        if self.mode == LIVE:
            self._report("live")

    async def run(self) -> None:
        """Checks the site on a timer when live, and whenever the parser changes."""
        await self.refresh()
        while True:
            await asyncio.sleep(min(1, self.poll_seconds))
            if (
                self._unreported is not None
                and time.monotonic() - self._reported_at >= REPORT_RETRY_SECONDS
            ):
                await self._send_report()
            try:
                if self._read_parser_mtime() != self.parser_mtime:
                    if self.mode == LIVE:
                        self._pause(["parser.py changed, so check its results."])
                    await self.refresh()
                elif self.checked_at is None or (
                    self.mode == LIVE
                    and time.time() - (self.checked_at or 0) >= self.poll_seconds
                ):
                    await self.refresh()
            except Exception:
                log.exception("Unexpected error")
                self._pause(["Something went wrong. See the terminal for details."])

    async def close(self) -> None:
        if self.mode == LIVE:
            # Or else it would take Jolly Roger a while to notice
            self._pause(["The scraper restarted."])
            await asyncio.wait(self._reports, timeout=5)
        if self._client is not None:
            await self._client.close()
        await self.jr.close()
