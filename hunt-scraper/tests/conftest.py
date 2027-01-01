import shutil
from pathlib import Path

import pytest

from hunt_scraper.client import SavedPagesClient
from hunt_scraper.engine import Engine
from hunt_scraper.jolly_roger import PreviewJollyRoger

FIXTURES = Path(__file__).parent / "fixtures"
ROOT = "https://mitmysteryfrhuntier.com"


@pytest.fixture
def site(tmp_path):
    """Saved pages that a test can change. Starts as the site was early on."""
    directory = tmp_path / "site"
    shutil.copytree(FIXTURES / "early", directory)

    class Site:
        path = directory

        def unlock_everything(self):
            shutil.copytree(FIXTURES / "all", directory, dirs_exist_ok=True)

        def edit(self, page, old, new):
            file = directory / f"{page}.html"
            text = file.read_text(encoding="utf-8")
            assert old in text
            file.write_text(text.replace(old, new, 1), encoding="utf-8")

        def add_scrapyard_puzzles(self, *slugs):
            rows = "".join(
                f'<tr><td class="puzzle-name"><a href="/puzzle/{s}">{s}</a></td>'
                '<td class="puzzle-answer"></td></tr>'
                for s in slugs
            )
            self.edit("round__scrapyard", "</tbody>", rows + "</tbody>")

    return Site()


@pytest.fixture
def jr():
    return PreviewJollyRoger()


@pytest.fixture
def make_engine(site, jr, tmp_path):
    def make(**kwargs):
        options = {"state_path": tmp_path / "state.json", **kwargs}
        defaults = {"url": ROOT, "saved_pages": "yes"}
        return Engine(
            lambda _: SavedPagesClient(ROOT, site.path),
            jr,
            defaults=defaults,
            **options,
        )

    return make


@pytest.fixture
async def live(make_engine):
    """An engine in live mode that has added the early puzzles."""
    engine = make_engine()
    await engine.refresh()
    await engine.accept(engine.plan["id"])
    await engine.go_live(engine.plan["id"])
    assert engine.mode == "live"
    return engine
