import { Mongo } from "meteor/mongo";
import type { PublishedScraperPause } from "../lib/publications/scraperPausesForSelf";
import { SCRAPER_PAUSES_COLLECTION } from "../lib/publications/scraperPausesForSelf";

// Hunts whose scraper's live mode has paused
export const ScraperPauses = new Mongo.Collection<PublishedScraperPause>(
  SCRAPER_PAUSES_COLLECTION,
);
