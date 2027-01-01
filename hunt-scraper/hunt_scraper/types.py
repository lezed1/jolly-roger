"""What a parser returns. Adapted from Checkmate's scraper_types.py (see NOTICE).

Round and Puzzle keep Checkmate's field names, so its example parsers for past
hunts can be pasted into parser.py with few changes:
https://github.com/bshimanuki/checkmate/blob/master/backend/services/scraper_examples.py
"""

import dataclasses
import re
import unicodedata
from urllib.parse import urlsplit


class ParseError(Exception):
    """The site doesn't look the way the parser expects."""


class AuthError(Exception):
    """The site didn't accept our login."""


def slugify(name: str) -> str:
    ascii_name = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode()
    ascii_name = re.sub(r"['’]", "", ascii_name)
    slug = re.sub(r"[^a-z0-9]+", "-", ascii_name.lower()).strip("-")
    return slug or name.strip().lower()


@dataclasses.dataclass(kw_only=True)
class Round:
    name: str
    link: str = ""
    # Becomes the round's tag, group:<slug>. Taken from a /round/<slug> or
    # /rounds/<slug> link if there is one, or else from the name.
    slug: str = ""

    def __post_init__(self):
        if not self.slug:
            match = re.search(r"/rounds?/([^/]+)/?$", urlsplit(self.link).path)
            self.slug = match[1] if match else slugify(self.name)


@dataclasses.dataclass(kw_only=True)
class Puzzle:
    name: str
    # None or "" for a puzzle we can see but that has no page yet
    link: str | None
    round_names: list[str] | None = None
    is_meta: bool | None = None
    is_solved: bool | None = None
    is_locked: bool | None = None
    answer: str = ""
    notes: str = ""
    # Tags beyond the ones that the planner works out from the round
    extra_tags: list[str] = dataclasses.field(default_factory=list)


@dataclasses.dataclass(kw_only=True)
class Issue:
    """Something a person should look at before we carry on.

    Live mode pauses on an issue until someone has accepted it. Issues are
    remembered by key, so give the same problem the same key every time, and put
    what makes it different (a round or a link) in the key.
    """

    key: str
    message: str


@dataclasses.dataclass(kw_only=True)
class Hunt:
    rounds: list[Round] = dataclasses.field(default_factory=list)
    puzzles: list[Puzzle] = dataclasses.field(default_factory=list)
    issues: list[Issue] = dataclasses.field(default_factory=list)
    locked_rounds: int = 0
