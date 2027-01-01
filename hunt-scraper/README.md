# Hunt scraper

Reads the puzzle list on a hunt site and adds the puzzles to Jolly Roger, with a
page for reviewing what it's about to do and for undoing what it did. Based on
[Checkmate](https://github.com/bshimanuki/checkmate)'s scraper.

## Setup

There isn't any to do on a server that runs `cloudformation/jolly-roger.yaml`,
which starts the scraper next to Jolly Roger. People who can add and delete puzzles
in a hunt get a Scraper link in Jolly Roger's navigation. The first time, enter your
team's login for the hunt site there. If you set the hunt's homepage in Jolly Roger,
the address is already filled in.

Each hunt in Jolly Roger has its own scraper. Jolly Roger checks who people are, and
gives the scraper what it needs each time someone uses the page (see
`imports/server/scraper.ts`). What it does in Jolly Roger is done as the last person
who used the page, and stops working if they can't edit the hunt anymore.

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

When that happens, or live mode stops for another reason, Jolly Roger shows a
notification to everyone who can use the scraper. The Scraper link also gets a red
mark, until someone goes live again or presses **Leave it off** on the scraper's page.
If the scraper crashes, that takes about 5 minutes. Turning live mode off with
**Pause** doesn't notify anyone.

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

It prints where to go and how to sign in. Press Ctrl+C to stop. Saving `parser.py`
takes effect right away. To skip entering the hunt site's login, copy `.env.example`
to `.env` and put it there.

To practice without the hunt site, use saved pages. Add this to `.env`:

```bash
HUNT_SAVED_PAGES=state/site
```

Then copy `tests/fixtures/early` to `state/site` before you start. Once you're live,
copy the files in `tests/fixtures/all` over it, to see what happens when rounds
unlock.

- To get the newest Jolly Roger, run `docker compose pull`.
- To try your own changes to Jolly Roger, build its image first, which takes a
  while, and doesn't start without the commit:
  `docker build --build-arg METEOR_GIT_COMMIT_HASH=$(git rev-parse HEAD) -t ghcr.io/lezed1/jolly-roger:latest ..`
- To start over with an empty database, run `docker compose down --volumes`.
- Puzzles don't get spreadsheets, since there's no Google account connected.

## On a server

Pushing changes in this directory to `main` publishes a new image, which Watchtower
puts on the server within a minute, without touching Jolly Roger. That puts every
hunt's scraper in planning mode, so go live again. Jolly Roger shows that as a pause.

The hunt site's login, the undo history and everything else that it remembers are in
Jolly Roger's database, so they survive replacing the server. Nobody can get the
password back out through Jolly Roger's API: that takes a token that only the scraper
gets. If two scrapers run at once, such as while the server is being replaced, the one
that was used first stops and says so, and only the newer one can save.

The scraper has no login of its own, so leave it on its default address, where
nothing outside the machine can reach it.

## During the hunt

Edit `hunt_scraper/parser.py`, which has notes at the top. Start with the two pages
and `is_logged_in` at the top of it. With the local setup above, the page shows the
new results each time you save. Push to `main` to put it on the server.

If a page's layout is new, save it into `tests/fixtures` to work on it offline.

## Tests

```bash
uv run pytest
```
