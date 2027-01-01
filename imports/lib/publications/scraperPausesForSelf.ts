import z from "zod";
import TypedPublication from "./TypedPublication";

export const SCRAPER_PAUSES_COLLECTION = "scraperPauses";

// A hunt whose scraper's live mode has paused
export interface PublishedScraperPause {
  _id: string;
  hunt: string;
  pause: {
    reasons: string[];
    since: Date;
    // Whether the current user has closed the notification about it
    dismissed: boolean;
  };
}

// In the hunts where the current user can use the scraper
export default new TypedPublication(
  "ScraperStates.publications.pausesForSelf",
  z.tuple([]),
);
