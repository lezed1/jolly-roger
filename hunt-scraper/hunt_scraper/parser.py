"""Reads the hunt site. THIS IS THE FILE TO EDIT DURING THE HUNT.

Saving this file makes the scraper read the site again with your changes, so
there's no need to restart it. In live mode, that also switches back to planning.

`parse` returns every round and puzzle that our team can see. When something
looks unfamiliar, add an Issue rather than guessing: the page shows it, and live
mode pauses until someone has looked. Raise ParseError if it's hopeless.

This version is for MIT Mystery FrHUNTier, which runs on gph-site. Checkmate has
parsers for many past hunts that can be adapted (see types.py).
"""

from bs4 import BeautifulSoup

from .client import BaseClient
from .types import Hunt, Issue, ParseError, Puzzle, Round

PUZZLES_PAGE = "/puzzles"
LOGIN_PAGE = "/login"

# What a puzzle without an answer yet shows in place of one
NO_ANSWER = {"", "???"}


def is_logged_in(soup: BeautifulSoup) -> bool:
    return soup.select_one("#nav-team-name .team-name") is not None


async def parse(client: BaseClient) -> Hunt:
    hunt = Hunt()
    page = await client.get(PUZZLES_PAGE)
    rounds_list = page.soup.find(id="rounds-list")
    if rounds_list is None:
        raise ParseError(f"{page.url} has no #rounds-list, so we can't find rounds.")

    for card in rounds_list.select(".round-container"):
        name = text_of(card.select_one(".round-name"))
        link = (card.get("href") or "").strip()
        if not link:
            hunt.locked_rounds += 1
        elif link.startswith("/round/"):
            round_ = Round(name=name, link=client.url(link))
            hunt.rounds.append(round_)
            await parse_round(client, hunt, round_)
        elif link.startswith("/puzzle/"):
            await parse_single_puzzle_round(client, hunt, name, link)
        else:
            hunt.issues.append(
                Issue(
                    key=f"odd-round-link:{link}",
                    message=f"The round “{name}” links to {link}, "
                    "which is neither a round nor a puzzle. It was left out.",
                )
            )

    report_missed_links(client, hunt, page.soup, where="the puzzles page")
    return hunt


async def parse_round(client: BaseClient, hunt: Hunt, round_: Round) -> None:
    page = await client.get(round_.link)
    if page.redirected:
        raise ParseError(f"{round_.link} sent us to {page.url} instead.")
    content = page.soup.select_one("div.content") or page.soup.body

    def add(link, *, name, answer="", is_meta=False):
        hunt.puzzles.append(
            Puzzle(
                name=name,
                link=client.url(link) if link else None,
                round_names=[round_.name],
                is_meta=is_meta,
                is_solved=answer not in NO_ANSWER,
                answer="" if answer in NO_ANSWER else answer,
            )
        )

    found = 0
    # Each round has its own design. Add new ones here.
    for row, name_selector, answer_selector in (
        ("#puzzle-table tr", ".puzzle-name", ".puzzle-answer"),  # Scrapyard
        (".table-of-contents-row", ".puzzle-link", ".answer"),  # Test Prep Center
    ):
        for element in content.select(row):
            cell = element.select_one(name_selector)
            if cell is None:
                continue  # a header
            a = cell if cell.name == "a" else cell.find("a")
            answer = text_of(element.select_one(answer_selector))
            add(a.get("href") if a else None, name=text_of(cell), answer=answer)
            found += 1

    if not found:
        hunt.issues.append(
            Issue(
                key=f"unknown-layout:{round_.slug}",
                message=f"“{round_.name}” has a layout we haven't seen before. "
                "Every puzzle link on its page is listed here: check the titles, "
                "and whether any are metas.",
            )
        )
        seen = set()
        for a in content.select('a[href*="/puzzle/"]:not(.meta-link)'):
            if a["href"] not in seen:
                seen.add(a["href"])
                add(a["href"], name=text_of(a) or await title_of(client, a["href"]))

    # A meta's link is part of a sentence ("begin the exam"), so its title has to
    # come from its own page
    for a in content.select("a.meta-link[href]"):
        add(a["href"], name=await title_of(client, a["href"]), is_meta=True)

    report_missed_links(client, hunt, page.soup, where=f"“{round_.name}”")


async def parse_single_puzzle_round(client, hunt: Hunt, name: str, link: str) -> None:
    """A round whose card opens its only puzzle, like Launch Pad."""
    page = await client.get(link)
    round_link = page.soup.select_one('.content a.btn[href^="/round/"]') or (
        page.soup.select_one('.top-more-actions a[href^="/round/"]')
    )
    round_ = Round(
        name=name,
        link=client.url(link),
        slug=round_link["href"].strip("/").split("/")[-1] if round_link else "",
    )
    hunt.rounds.append(round_)
    hunt.puzzles.append(
        Puzzle(
            name=await title_of(client, link),
            link=client.url(link),
            round_names=[name],
        )
    )
    hunt.issues.append(
        Issue(
            key=f"single-puzzle-round:{round_.slug}",
            message=f"“{name}” opens a puzzle directly, with no round page. If "
            "it's the final meta, add is:metameta to its tags.",
        )
    )


async def title_of(client: BaseClient, link: str) -> str:
    title = await client.title(link)
    if title is None:
        raise ParseError(f"Couldn't open {client.url(link)} to read its title.")
    return title


def report_missed_links(client, hunt: Hunt, soup: BeautifulSoup, *, where) -> None:
    """Our safety net: notice puzzle and round links that we didn't pick up."""
    known = {p.link for p in hunt.puzzles} | {r.link for r in hunt.rounds}
    content = soup.select_one("div.content") or soup.body
    for a in content.select('a[href*="/puzzle/"], a[href*="/round/"]'):
        url = client.url(a["href"])
        if url not in known:
            known.add(url)
            hunt.issues.append(
                Issue(
                    key=f"missed-link:{url}",
                    message=f"{where} links to {url}, which we didn't recognize "
                    "as a puzzle or a round. It was left out.",
                )
            )


def text_of(element) -> str:
    return " ".join(element.get_text(" ").split()) if element else ""
