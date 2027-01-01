import { Meteor } from "meteor/meteor";
import Logger from "../Logger";
import ScraperStates from "./models/ScraperStates";

// The scraper tells us when live mode pauses, but it can't if it crashed or can't
// reach us. So we also count it as paused if we haven't heard from it for this
// long. It normally checks the hunt site every minute, and pauses by itself
// after three failures.
const SILENT_MS = 5 * 60 * 1000;
const SWEEP_INTERVAL_MS = 30 * 1000;

export function pauseLiveScrapers(
  which: { hunt: string } | { liveAt: { $lt: Date } },
  reason: string,
): Promise<number> {
  return ScraperStates.updateAsync(
    { $and: [{ liveAt: { $exists: true } }, which] },
    {
      $set: {
        pause: { reasons: [reason], since: new Date(), dismissedBy: [] },
      },
      $unset: { liveAt: 1 },
    },
    { multi: true },
  );
}

export async function pauseSilentScrapers(now = new Date()): Promise<void> {
  const paused = await pauseLiveScrapers(
    { liveAt: { $lt: new Date(now.getTime() - SILENT_MS) } },
    "The scraper hasn't checked the hunt site for 5 minutes. It may have stopped.",
  );
  if (paused > 0) {
    Logger.warn("A live hunt scraper went silent", { paused });
  }
}

Meteor.setInterval(() => {
  pauseSilentScrapers().catch((error) => {
    Logger.error("Couldn't check for silent hunt scrapers", { error });
  });
}, SWEEP_INTERVAL_MS);
