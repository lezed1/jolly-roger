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

## Testing with a local Jolly Roger

With [Docker](https://docs.docker.com/get-started/get-docker/), this runs both on
your computer, and sets up a hunt and an admin to test with:

```bash
cd hunt-scraper
docker compose up --build
```

It prints where to go and how to sign in. Press Ctrl+C to stop. The hunt site's
settings come from `.env`, and the `JR_` ones there are ignored. Saving `parser.py`
takes effect right away, like it does without Docker.

To practice without the hunt site, use saved pages. Add this to `.env`:

```bash
HUNT_SAVED_PAGES=state/site
```

Then copy `tests/fixtures/early` to `state/site` before you start. Once you're live,
copy the files in `tests/fixtures/all` over it, to see what happens when rounds
unlock.

- To get the newest Jolly Roger, run `docker compose pull`.
- To try your own changes to Jolly Roger, build its image first, which takes a
  while: `docker build -t ghcr.io/lezed1/jolly-roger:latest ..`
- To start over with an empty database, run `docker compose down --volumes`.
- Puzzles don't get spreadsheets, since there's no Google account connected.

## On a server

`cloudformation/jolly-roger.yaml` runs the scraper next to Jolly Roger. Pushing
changes in this directory to `main` publishes a new image, which Watchtower puts on
the server within a minute, without touching Jolly Roger.

Its settings are in an encrypted Systems Manager parameter called `hunt-scraper`,
with the same contents as `.env.example`. To make or change it, in the AWS console,
go to Systems Manager > Parameter Store, and choose the type SecureString. The
scraper reads it when it starts, so after a change, either push a change to the
scraper or run `sudo docker restart hunt-scraper` on the server.

Whenever it restarts, it's in planning mode, so go live again. The undo history is
in `/var/lib/hunt-scraper` on the server, and is lost if the server is replaced.

People who can add and delete puzzles in a hunt get a Scraper link in Jolly
Roger's navigation, which opens it at `/scraper/<hunt id>/`. Jolly Roger checks
who they are (see `imports/server/scraper.ts`), so leave the scraper on its default
address, where nothing outside the machine can reach it. `JR_HUNT_ID` is the only
hunt that it accepts.

## During the hunt

Edit `hunt_scraper/parser.py`, which has notes at the top. The page shows the new
results each time you save. Start by setting `HUNT_URL`, and the two pages and
`is_logged_in` at the top of the parser. Turn off `HUNT_POST_HUNT_MODE`.

If a page's layout is new, save it into `tests/fixtures` to work on it offline.

## Tests

```bash
uv run pytest
```
