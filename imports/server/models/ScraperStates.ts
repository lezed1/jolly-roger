import { z } from "zod";
import { foreignKey, nonEmptyString } from "../../lib/typedModel/customTypes";
import type { ModelType } from "../../lib/typedModel/Model";
import Model from "../../lib/typedModel/Model";
import withTimestamps from "../../lib/typedModel/withTimestamps";

// What the hunt scraper (see hunt-scraper/README.md) remembers about a hunt, so
// that it survives replacing the server. Server-only, since the state has the
// team's password for the hunt site in it.
const ScraperState = withTimestamps(
  z.object({
    hunt: foreignKey,
    // Needed to read or write the state. Only the scraper gets it (see
    // imports/server/scraper.ts), so that nobody can use their API key to read
    // the password.
    token: nonEmptyString,
    // The scraper that loaded the state last. Only that one can save it, so that
    // one on an old server can't overwrite what a newer one did.
    writer: nonEmptyString.optional(),
    // JSON. Only the scraper knows what's in it.
    state: nonEmptyString.optional(),
    // While live mode is on, when the scraper last checked the hunt site
    liveAt: z.date().optional(),
    // Set when live mode stopped without anyone turning it off, until someone
    // turns it back on or says to leave it off
    pause: z
      .object({
        reasons: nonEmptyString.array(),
        since: z.date(),
        // Who has closed the notification about it
        dismissedBy: foreignKey.array(),
      })
      .optional(),
  }),
);

const ScraperStates = new Model("jr_scraper_states", ScraperState);
ScraperStates.addIndex({ hunt: 1 }, { unique: true });
ScraperStates.addIndex({ liveAt: 1 });
export type ScraperStateType = ModelType<typeof ScraperStates>;

export default ScraperStates;
