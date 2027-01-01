from hunt_scraper import parser
from hunt_scraper.client import SavedPagesClient

from .conftest import FIXTURES, ROOT


async def parse(directory):
    return await parser.parse(SavedPagesClient(ROOT, directory))


async def test_early_in_the_hunt():
    hunt = await parse(FIXTURES / "early")
    assert [r.slug for r in hunt.rounds] == ["scrapyard"]
    assert hunt.locked_rounds == 2
    assert len(hunt.puzzles) == 7
    assert hunt.puzzles[0].name == "Counting Stars"
    assert hunt.puzzles[0].link == f"{ROOT}/puzzle/counting-stars"
    assert not any(p.is_solved or p.is_meta for p in hunt.puzzles)
    assert hunt.issues == []


async def test_everything_unlocked():
    hunt = await parse(FIXTURES / "all")
    assert [r.slug for r in hunt.rounds] == [
        "scrapyard",
        "test-prep-center",
        "launch-pad",
    ]
    assert len(hunt.puzzles) == 14
    # Metas are named after their own pages, not the sentences that link to them
    assert [p.name for p in hunt.puzzles if p.is_meta] == [
        "Assembling Your Rocket",
        "MIIIT Assessment Aptitude Test",
    ]
    assert hunt.puzzles[-1].name == "Blastoff!"
    assert [i.key for i in hunt.issues] == ["single-puzzle-round:launch-pad"]


async def test_answers(site):
    site.edit("round__scrapyard", "<div></div>", "<div>NEUTRON STAR</div>")
    puzzle = (await parse(site.path)).puzzles[0]
    assert (puzzle.is_solved, puzzle.answer) == (True, "NEUTRON STAR")


async def test_unknown_layout_lists_every_link_and_raises_an_issue(site):
    site.edit("round__scrapyard", 'id="puzzle-table"', 'id="something-new"')
    hunt = await parse(site.path)
    assert len(hunt.puzzles) == 7
    assert [i.key for i in hunt.issues] == ["unknown-layout:scrapyard"]


async def test_notices_links_that_it_did_not_understand(site):
    site.edit(
        "round__scrapyard", "</table>", '</table><a href="/puzzle/secret">psst</a>'
    )
    hunt = await parse(site.path)
    assert len(hunt.puzzles) == 7
    assert [i.key for i in hunt.issues] == [f"missed-link:{ROOT}/puzzle/secret"]
