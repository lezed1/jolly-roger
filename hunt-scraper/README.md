# Hunt scraper

Reads the puzzle list on a hunt site and adds the puzzles to Jolly Roger, with a
page for reviewing what it's about to do and for undoing what it did. Based on
[Checkmate](https://github.com/bshimanuki/checkmate)'s scraper.

## Setup

You need [uv](https://docs.astral.sh/uv/) and a Jolly Roger server running this
branch, which adds API endpoints for listing and deleting puzzles.

```bash
cd hunt-scraper
cp .env.example .env # then fill it in
uv run hunt-scraper
```

Then open <http://localhost:8765>. On Windows, you can double-click
`start-windows.cmd` instead, which does all of this. Only run one copy per hunt.

To look around without touching Jolly Roger, leave the `JR_` settings empty or
add `--preview`. To also skip the hunt site, use saved pages:

```bash
uv run hunt-scraper --preview --saved-pages tests/fixtures/all
```

## Using it

**Planning mode** shows what would be added. You can change titles, tags and a
round's group, or uncheck a puzzle. Nothing is added until you press the button,
and then only what the page shows.

**Live mode** checks the site every minute and adds new puzzles by itself. It
adds nothing and goes back to planning mode when:

- there's a new round
- there are more than 5 new puzzles at once (`MAX_NEW_PUZZLES`)
- a page has links or a layout that the parser doesn't recognize
- puzzles that used to be on the site are gone
- a new puzzle has the same title as one that's already in Jolly Roger
- the site can't be read, or Jolly Roger doesn't accept a puzzle

**Undo** is in the history at the bottom of the page. It deletes the puzzles that
one batch added, or everything back to that batch, and goes back to planning mode.
It keeps puzzles that have an answer, and never touches puzzles that people added
themselves. Discord announcements of new puzzles can't be taken back.

If someone renames a round's `group:` tag in Jolly Roger, change it on this page
too, so that the round's next puzzles get the new one.

## On a server

Run it on the same machine as Jolly Roger. People who can add and delete puzzles
in a hunt get a Scraper link in Jolly Roger's navigation, which opens it at
`/scraper/<hunt id>/`. Jolly Roger checks who they are (see
`imports/server/scraper.ts`), so leave the scraper on its default address, where
nothing outside the machine can reach it. `JR_HUNT_ID` is the only hunt that it
accepts.

## During the hunt

Edit `hunt_scraper/parser.py`, which has notes at the top. The page shows the new
results each time you save. Start by setting `HUNT_URL`, and the two pages and
`is_logged_in` at the top of the parser. Turn off `HUNT_POST_HUNT_MODE`.

If a page's layout is new, save it into `tests/fixtures` to work on it offline.

## Tests

```bash
uv run pytest
```
