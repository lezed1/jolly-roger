"""Works out what to add, by comparing the hunt site with Jolly Roger.

Nothing here changes anything. The matching of links and names is adapted from
auto_create_new_puzzles in Checkmate's tasks.py (see NOTICE).
"""

import hashlib
import json
import re
from collections import Counter
from urllib.parse import urljoin, urlsplit, urlunsplit

from .types import Hunt, Issue

# Where a puzzle stands. Only NEW puzzles get created.
NEW = "new"
EXISTS = "exists"  # in Jolly Roger already, whoever added it
SKIPPED = "skipped"  # unchecked by someone in the proposal
DELETED = "deleted"  # we added it, and someone has deleted it in Jolly Roger
LOCKED = "locked"  # visible on the site, but not open yet


def canonical_link(link: str) -> str:
    """Links that open the same page compare equal."""
    scheme, host, path, query, _ = urlsplit(link.strip())
    return urlunsplit((scheme.lower(), host.lower(), path.rstrip("/"), query, ""))


def reduced_name(name: str) -> str:
    return re.sub(r"[\W_]+", "", name).lower()


def tags_for(round_tags: list[str], is_meta: bool, extra: list[str]) -> list[str]:
    tags = [f"group:{tag}" for tag in round_tags]
    if is_meta:
        tags += ["is:meta", *(f"meta-for:{tag}" for tag in round_tags)]
    return list(dict.fromkeys([*tags, *extra]))


def build_plan(hunt: Hunt, jr_puzzles: list[dict], state: dict, root: str) -> dict:
    """`state` is the engine's saved state. Returns JSON for the page."""
    issues = list(hunt.issues)
    overrides = state["puzzle_overrides"]

    jr_by_link = {canonical_link(p["url"]): p for p in jr_puzzles if p.get("url")}
    jr_by_name = {reduced_name(p["title"]): p for p in jr_puzzles}
    created_by_us = {
        item["key"]
        for batch in state["batches"]
        for item in batch["items"]
        if item["status"] == "created"
    }

    rounds, round_by_name = [], {}
    for site_round in hunt.rounds:
        if site_round.name in round_by_name:
            continue
        slug = site_round.slug
        entry = {
            "slug": slug,
            "name": site_round.name,
            "link": urljoin(root, site_round.link) if site_round.link else None,
            "tag": state["round_tags"].get(slug) or slug,
            "is_new": slug not in state["approved_rounds"],
            "puzzles": [],
        }
        rounds.append(entry)
        round_by_name[site_round.name] = entry

    # The same puzzle can be listed under several rounds
    merged: dict[str, dict] = {}
    for puzzle in hunt.puzzles:
        link = urljoin(root, puzzle.link) if puzzle.link else None
        locked = puzzle.is_locked if puzzle.is_locked is not None else not link
        names = puzzle.round_names or []
        key = canonical_link(link) if link else f"locked:{names}:{puzzle.name}"
        if key in merged:
            merged[key]["rounds"] += [
                n for n in names if n not in merged[key]["rounds"]
            ]
            continue
        merged[key] = {
            "puzzle": puzzle,
            "link": link,
            "locked": locked or not link,
            "rounds": list(names),
        }

    creates = []
    for key, entry in merged.items():
        puzzle, override = entry["puzzle"], overrides.get(key, {})
        in_rounds = []
        for name in entry["rounds"]:
            if name not in round_by_name:
                issues.append(
                    Issue(
                        key=f"unknown-round:{name}",
                        message=f"“{puzzle.name}” is in “{name}”, which isn't in the "
                        "list of rounds.",
                    )
                )
            else:
                in_rounds.append(round_by_name[name])

        title = override.get("title") or puzzle.name.strip()
        default_tags = tags_for(
            [r["tag"] for r in in_rounds], bool(puzzle.is_meta), puzzle.extra_tags
        )
        existing = jr_by_link.get(key)
        skip = override.get("skip")
        if existing:
            status = EXISTS
        elif entry["locked"]:
            status = LOCKED
        elif key in created_by_us and skip is not False:
            status = DELETED
        elif skip:
            status = SKIPPED
        else:
            status = NEW

        row = {
            "key": key,
            "link": entry["link"],
            "title": title,
            "tags": override.get("tags", default_tags),
            "edited": "title" in override or "tags" in override,
            "is_meta": bool(puzzle.is_meta),
            "solved": bool(puzzle.is_solved),
            "answer": puzzle.answer,
            "notes": puzzle.notes,
            "status": status,
            "jr_id": existing["_id"] if existing else None,
            "jr_title": existing["title"] if existing else None,
        }

        if status == NEW:
            creates.append(row)
            if not title:
                issues.append(
                    Issue(key=f"no-title:{key}", message=f"{key} has no title.")
                )
            if not in_rounds:
                issues.append(
                    Issue(
                        key=f"no-round:{key}",
                        message=f"“{title}” isn't in any round, so it has no group.",
                    )
                )
            twin = jr_by_name.get(reduced_name(title))
            if twin and reduced_name(title):
                issues.append(
                    Issue(
                        key=f"same-title:{key}",
                        message=f"Jolly Roger already has a puzzle called "
                        f"“{twin['title']}”, with "
                        + (f"the link {twin['url']}" if twin.get("url") else "no link")
                        + ". Uncheck this one if they're the same puzzle.",
                    )
                )

        if in_rounds:
            in_rounds[0]["puzzles"].append(row)
        else:
            if not rounds or rounds[-1]["slug"] is not None:
                rounds.append(
                    {
                        "slug": None,
                        "name": "No round",
                        "link": None,
                        "tag": None,
                        "is_new": False,
                        "puzzles": [],
                    }
                )
            rounds[-1]["puzzles"].append(row)

    for name, count in Counter(reduced_name(c["title"]) for c in creates).items():
        if count > 1 and name:
            title = next(
                c["title"] for c in creates if reduced_name(c["title"]) == name
            )
            issues.append(
                Issue(
                    key=f"repeated-title:{name}",
                    message=f"{count} new puzzles are called “{title}”.",
                )
            )

    # If puzzles vanish, the parser has probably stopped understanding the site
    gone = [title for key, title in state["known"].items() if key not in merged]
    if gone:
        shown = ", ".join(f"“{t}”" for t in gone[:5])
        issues.append(
            Issue(
                key="gone:" + digest(sorted(gone)),
                message=f"The site used to list {shown}"
                + (f" and {len(gone) - 5} more" if len(gone) > 5 else "")
                + ", and no longer does.",
            )
        )

    unique = {i.key: i for i in issues}
    plan = {
        "rounds": rounds,
        "locked_rounds": hunt.locked_rounds,
        "issues": [
            {"key": i.key, "message": i.message, "accepted": i.key in state["accepted"]}
            for i in unique.values()
        ],
        "new_count": len(creates),
        "total": len(merged),
    }
    plan["id"] = digest(plan)
    return plan


def new_puzzles(plan: dict) -> list[dict]:
    return [p for r in plan["rounds"] for p in r["puzzles"] if p["status"] == NEW]


def pause_reasons(plan: dict, max_new: int) -> list[str]:
    """Why live mode shouldn't apply this plan by itself. Empty means go ahead."""
    reasons = [
        f"New round: “{r['name']}”, with {len(r['puzzles'])} "
        + ("puzzle." if len(r["puzzles"]) == 1 else "puzzles.")
        for r in plan["rounds"]
        if r["is_new"]
    ]
    reasons += [i["message"] for i in plan["issues"] if not i["accepted"]]
    if plan["new_count"] > max_new:
        reasons.append(
            f"{plan['new_count']} new puzzles at once is more than the limit of "
            f"{max_new}."
        )
    return reasons


def digest(value) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()[:16]
