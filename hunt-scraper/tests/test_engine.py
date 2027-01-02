import asyncio
import shutil
import types
from pathlib import Path

import pytest

from hunt_scraper import parser
from hunt_scraper.engine import UserError
from hunt_scraper.jolly_roger import JollyRogerError, TakenOverError

from .conftest import ROOT


def rows(engine):
    return {p["title"]: p for r in engine.plan["rounds"] for p in r["puzzles"]}


def key(slug):
    return f"{ROOT}/puzzle/{slug}"


async def test_proposes_without_changing_anything(make_engine, jr):
    engine = make_engine()
    await engine.refresh()
    assert engine.mode == "planning"
    assert engine.plan["new_count"] == 7
    assert rows(engine)["Misprints"]["tags"] == ["group:scrapyard"]
    assert jr.puzzles == {}


async def test_meta_tags(make_engine, site):
    site.unlock_everything()
    engine = make_engine()
    await engine.refresh()
    assert rows(engine)["Assembling Your Rocket"]["tags"] == [
        "group:scrapyard",
        "is:meta",
        "meta-for:scrapyard",
    ]
    await engine.set_round_tag("scrapyard", "group:yard")
    assert rows(engine)["Assembling Your Rocket"]["tags"] == [
        "group:yard",
        "is:meta",
        "meta-for:yard",
    ]


async def test_accept_creates_what_was_reviewed(make_engine, jr):
    engine = make_engine()
    await engine.refresh()
    old_id = engine.plan["id"]
    await engine.set_puzzle(key("misprints"), {"skip": True})
    await engine.set_puzzle(key("subsystem"), {"title": "Sub", "tags": ["x"]})
    with pytest.raises(UserError):
        await engine.accept(old_id)
    assert jr.puzzles == {}

    await engine.accept(engine.plan["id"])
    created = {p["title"]: p["tags"] for p in jr.puzzles.values()}
    assert len(created) == 6
    assert "Misprints" not in created
    assert created["Sub"] == ["x"]
    assert engine.plan["new_count"] == 0


async def test_cannot_go_live_with_puzzles_left_to_add(make_engine):
    engine = make_engine()
    await engine.refresh()
    with pytest.raises(UserError):
        await engine.go_live(engine.plan["id"])
    assert engine.mode == "planning"


async def test_leaves_puzzles_alone_that_people_added(make_engine, jr):
    await jr.create_puzzle(title="Renamed", url=key("misprints") + "/", tags=[])
    engine = make_engine()
    await engine.refresh()
    await engine.accept(engine.plan["id"])
    assert len(jr.puzzles) == 7
    await engine.undo([engine.state["batches"][0]["id"]])
    assert [p["title"] for p in jr.puzzles.values()] == ["Renamed"]


async def test_live_adds_new_puzzles(live, site, jr):
    site.add_scrapyard_puzzles("one", "two")
    await live.refresh()
    assert live.mode == "live"
    assert len(jr.puzzles) == 9
    assert live.state["batches"][-1]["source"] == "live"
    await live.refresh()
    assert len(jr.puzzles) == 9


async def test_live_pauses_for_a_new_round(live, site, jr):
    site.unlock_everything()
    await live.refresh()
    assert live.mode == "planning"
    assert len(jr.puzzles) == 7
    assert any("Test Prep Center" in r for r in live.pause_reasons)
    # Accepting it is all that it takes to go live again
    await live.accept(live.plan["id"])
    await live.go_live(live.plan["id"])
    await live.refresh()
    assert live.mode == "live"
    assert len(jr.puzzles) == 14


async def test_live_pauses_for_too_many_puzzles(live, site, jr):
    site.add_scrapyard_puzzles(*"abcdef")
    await live.refresh()
    assert live.mode == "planning"
    assert len(jr.puzzles) == 7


async def test_live_pauses_when_puzzles_vanish(live, site):
    site.edit("round__scrapyard", 'href="/puzzle/misprints"', "")
    await live.refresh()
    assert live.mode == "planning"
    assert "“Misprints”" in live.pause_reasons[0]


async def test_live_pauses_for_a_twin(live, site, jr):
    await jr.create_puzzle(title="One!", url=key("typo"), tags=[])
    site.add_scrapyard_puzzles("one")
    await live.refresh()
    assert live.mode == "planning"
    assert len(jr.puzzles) == 8


async def test_live_pauses_when_the_page_is_not_understood(live, site):
    site.edit("puzzles", "rounds-list", "surprise")
    await live.refresh()
    assert live.mode == "planning"
    assert "rounds-list" in live.error


async def test_live_rides_out_a_brief_outage(live, jr, monkeypatch):
    async def down():
        raise JollyRogerError("down")

    monkeypatch.setattr(jr, "list_puzzles", down)
    await live.refresh()
    await live.refresh()
    assert live.mode == "live"
    await live.refresh()
    assert live.mode == "planning"


async def test_undo_removes_a_batch_and_offers_it_again(live, site, jr):
    site.add_scrapyard_puzzles("one", "two")
    await live.refresh()
    result = await live.undo([live.state["batches"][-1]["id"]])
    assert result == {"deleted": 2, "kept": 0, "failed": 0}
    assert len(jr.puzzles) == 7
    # Live mode would only add them again
    assert live.mode == "planning"
    assert live.plan["new_count"] == 2


async def test_undo_everything_needs_review_again(live, jr):
    await live.undo([b["id"] for b in live.state["batches"]])
    assert jr.puzzles == {}
    assert live.plan["rounds"][0]["is_new"]


async def test_undo_keeps_solved_puzzles(live, jr):
    next(iter(jr.puzzles.values()))["answers"] = ["ANSWER"]
    result = await live.undo([live.state["batches"][0]["id"]])
    assert result == {"deleted": 6, "kept": 1, "failed": 0}
    assert len(jr.puzzles) == 1


async def test_does_not_add_back_what_people_deleted(live, jr):
    puzzle_id = next(iter(jr.puzzles))
    await jr.delete_puzzle(puzzle_id)
    await live.refresh()
    assert live.mode == "live"
    assert len(jr.puzzles) == 6
    await live.set_puzzle(key("counting-stars"), {"skip": False})
    assert live.plan["new_count"] == 1


async def test_undo_covers_a_create_that_timed_out(make_engine, jr, monkeypatch):
    create = jr.create_puzzle

    async def times_out(**kwargs):
        await create(**kwargs)
        raise JollyRogerError("timed out")

    engine = make_engine()
    await engine.refresh()
    monkeypatch.setattr(jr, "create_puzzle", times_out)
    await engine.accept(engine.plan["id"])
    assert len(jr.puzzles) == 3  # gives up after that many in a row
    await engine.undo([engine.state["batches"][0]["id"]])
    assert jr.puzzles == {}


async def test_stopping_a_batch(make_engine, jr, monkeypatch):
    engine = make_engine()
    await engine.refresh()
    create = jr.create_puzzle

    async def stop_after_first(**kwargs):
        await engine.pause()
        return await create(**kwargs)

    monkeypatch.setattr(jr, "create_puzzle", stop_after_first)
    await engine.accept(engine.plan["id"])
    assert len(jr.puzzles) == 1
    assert engine.plan["new_count"] == 6


async def test_adds_a_few_at_a_time(make_engine, site, jr, monkeypatch):
    site.unlock_everything()
    engine = make_engine()
    await engine.refresh()
    proposed = [
        p["title"]
        for r in engine.plan["rounds"]
        for p in r["puzzles"]
        if p["status"] == "new"
    ]
    create = jr.create_puzzle
    now = most = 0

    async def slow(**kwargs):
        nonlocal now, most
        now += 1
        most = max(most, now)
        await asyncio.sleep(0.01)
        now -= 1
        return await create(**kwargs)

    monkeypatch.setattr(jr, "create_puzzle", slow)
    await engine.accept(engine.plan["id"])
    assert most == 5
    items = engine.state["batches"][0]["items"]
    assert [i["title"] for i in items] == proposed
    assert {i["status"] for i in items} == {"created"}
    assert all(jr.puzzles[i["id"]]["title"] == i["title"] for i in items)


async def test_gives_up_after_a_few_failures(make_engine, site, jr, monkeypatch):
    site.unlock_everything()
    engine = make_engine()
    await engine.refresh()

    async def down(**_):
        await asyncio.sleep(0)
        raise JollyRogerError("down", 500)

    monkeypatch.setattr(jr, "create_puzzle", down)
    await engine.accept(engine.plan["id"])
    items = engine.state["batches"][0]["items"]
    # Not all 14: just the ones that were on the way by the third failure
    assert len(items) == 7
    assert all(set(i) >= {"key", "status"} and "asked" not in i for i in items)


async def test_history_survives_a_restart(live, make_engine, jr):
    engine = make_engine()
    await engine.refresh()
    assert engine.mode == "planning"
    assert engine.plan["new_count"] == 0
    await engine.undo([engine.state["batches"][0]["id"]])
    assert jr.puzzles == {}


async def test_waits_for_the_saved_state(live, make_engine, jr, monkeypatch):
    """Or else we'd save an empty one over it."""
    load, before = jr.load_state, jr._state

    async def down():
        raise JollyRogerError("down")

    monkeypatch.setattr(jr, "load_state", down)
    engine = make_engine()
    await engine.refresh()
    assert engine.error == "down"
    assert not engine.snapshot()["settings"]["needed"]
    with pytest.raises(JollyRogerError):
        await engine.set_round_tag("scrapyard", "yard")
    with pytest.raises(JollyRogerError):
        await engine.set_puzzle(key("misprints"), {"skip": True})
    with pytest.raises(JollyRogerError):
        await engine.set_settings({"url": ROOT, "username": "x", "password": "y"})
    with pytest.raises(UserError, match="Nothing was undone"):
        await engine.undo([live.state["batches"][0]["id"]])
    assert jr._state == before
    assert len(jr.puzzles) == 7

    monkeypatch.setattr(jr, "load_state", load)
    await engine.refresh()
    assert engine.error is None
    assert len(engine.state["batches"]) == 1


async def test_adds_nothing_that_it_cannot_save(make_engine, jr, monkeypatch):
    engine = make_engine()
    await engine.refresh()
    save = jr.save_state

    async def down(_):
        raise JollyRogerError("down")

    monkeypatch.setattr(jr, "save_state", down)
    with pytest.raises(JollyRogerError):
        await engine.accept(engine.plan["id"])
    assert jr.puzzles == {}
    await engine.refresh()
    assert engine.error == "down"

    monkeypatch.setattr(jr, "save_state", save)
    await engine.refresh()
    assert engine.error is None
    await engine.accept(engine.plan["id"])
    assert len(jr.puzzles) == 7


async def test_undo_covers_what_was_added_before_saving_failed(
    live, site, jr, monkeypatch
):
    save, create = jr.save_state, jr.create_puzzle

    async def down(_):
        raise JollyRogerError("down")

    async def create_then_break(**kwargs):
        monkeypatch.setattr(jr, "save_state", down)
        return await create(**kwargs)

    monkeypatch.setattr(jr, "create_puzzle", create_then_break)
    site.add_scrapyard_puzzles("one", "two")
    await live.refresh()
    assert len(jr.puzzles) == 9
    assert live.mode == "planning"
    assert live.pause_reasons == ["down"]

    monkeypatch.setattr(jr, "save_state", save)
    await live.undo([live.state["batches"][-1]["id"]])
    assert len(jr.puzzles) == 7


async def test_an_old_scraper_gives_way_to_a_new_one(live, site, jr, monkeypatch):
    save, before = jr.save_state, jr._state

    async def taken_over(_):
        raise TakenOverError("taken over", 409)

    monkeypatch.setattr(jr, "save_state", taken_over)
    site.add_scrapyard_puzzles("one")
    await live.refresh()
    assert live.mode == "planning"
    assert "taken over" in live.pause_reasons[0]
    assert len(jr.puzzles) == 7
    assert jr._state == before

    # Using it again starts from what's saved
    monkeypatch.setattr(jr, "save_state", save)
    await live.refresh()
    assert len(live.state["batches"]) == 1
    assert live.plan["new_count"] == 1


async def reported(engine, jr):
    """What Jolly Roger was told last."""
    while engine._reports:
        await asyncio.wait(engine._reports)
    return jr.status


async def test_reports_live_mode_after_every_check(live, jr):
    assert await reported(live, jr) == {"mode": "live"}
    jr.status = None
    await live.refresh()
    assert await reported(live, jr) == {"mode": "live"}
    jr.status = None
    await live.pause()
    assert await reported(live, jr) == {"mode": "off"}
    await live.refresh()
    assert await reported(live, jr) == {"mode": "off"}


async def test_reports_why_it_paused(live, site, jr):
    site.unlock_everything()
    await live.refresh()
    assert await reported(live, jr) == {
        "mode": "paused",
        "reasons": live.pause_reasons,
    }
    assert live.snapshot()["alerting"]
    # Adding the puzzles isn't enough
    await live.accept(live.plan["id"])
    assert live.snapshot()["alerting"]
    await live.go_live(live.plan["id"])
    assert await reported(live, jr) == {"mode": "live"}
    assert not live.snapshot()["alerting"]


async def test_reports_when_undoing_turns_it_off(live, jr):
    await live.undo([live.state["batches"][0]["id"]], "Zoë")
    status = await reported(live, jr)
    assert status == {"mode": "paused", "reasons": ["Zoë undid some puzzles."]}
    await live.leave_off()
    assert await reported(live, jr) == {"mode": "off"}


async def test_planning_reports_nothing(make_engine, site, jr):
    jr.status = {"mode": "off", "untouched": True}
    engine = make_engine()
    await engine.refresh()
    await engine.accept(engine.plan["id"])
    site.edit("puzzles", "rounds-list", "surprise")
    await engine.refresh()
    assert (await reported(engine, jr))["untouched"]


async def test_says_so_when_it_restarts(live, make_engine, jr):
    await live.close()
    assert jr.status == {"mode": "paused", "reasons": ["The scraper restarted."]}
    engine = make_engine()
    await engine.refresh()
    assert engine.alerting
    assert engine.pause_reasons == ["The scraper restarted."]


async def test_reports_again_if_that_failed(live, site, jr, monkeypatch):
    await reported(live, jr)
    report = jr.report_status

    async def down(_):
        raise JollyRogerError("down")

    monkeypatch.setattr(jr, "report_status", down)
    site.unlock_everything()
    await live.refresh()
    assert (await reported(live, jr)) == {"mode": "live"}

    monkeypatch.setattr(jr, "report_status", report)
    monkeypatch.setattr("hunt_scraper.engine.REPORT_RETRY_SECONDS", 0)
    live.poll_seconds = 0.01
    running = asyncio.create_task(live.run())
    async with asyncio.timeout(5):
        while jr.status["mode"] != "paused":
            await asyncio.sleep(0.01)
    running.cancel()


async def test_edits_to_the_parser_take_effect(make_engine, tmp_path):
    file = tmp_path / "parser.py"
    shutil.copy(Path(parser.__file__), file)
    module = types.ModuleType("hunt_scraper.edited_parser")
    module.__dict__.update(__file__=str(file), __package__="hunt_scraper")
    good = file.read_text(encoding="utf-8")
    exec(good, module.__dict__)  # noqa: S102
    engine = make_engine(parser_module=module)
    await engine.refresh()

    file.write_text(good + "\ndef broken(\n", encoding="utf-8")
    await engine.refresh()
    assert "SyntaxError" in engine.error
    await engine.refresh()
    assert "SyntaxError" in engine.error  # not quietly using the old version

    file.write_text(
        good.replace("answer in NO_ANSWER else answer", "True else ''"),
        encoding="utf-8",
    )
    await engine.refresh()
    assert engine.error is None
    assert engine.plan["new_count"] == 7
