import { Meteor } from "meteor/meteor";
import bodyParser from "body-parser";
import express from "express";
import z from "zod";
import { nonEmptyString } from "../../../lib/typedModel/customTypes";
import { scraperUser } from "../../access";
import ScraperStates from "../../models/ScraperStates";
import { pauseLiveScrapers } from "../../scraperPauses";
import validatedHandler from "../validatedHandler";

// Where the hunt scraper keeps its state. Besides an API key, these need the
// token that we only give to the scraper.
const scraperStates = express.Router();

const HuntParams = z.strictObject({ huntId: z.string() });
const Credentials = { token: nonEmptyString, writer: nonEmptyString };

// It has every puzzle and its history in it, which can be more than the default
// limit of 100 kB
const parseBody = bodyParser.json({ limit: "10mb" });

// POST /hunts/:huntId/scraperState/load - get the state, and become the only one
// that can save it
scraperStates.post(
  "/:huntId/scraperState/load",
  parseBody,
  validatedHandler("POST /hunts/:huntId/scraperState/load", {
    params: HuntParams,
    body: z.strictObject(Credentials),
    access: scraperUser,
    async run({ params: { huntId }, body: { token, writer } }, _, res) {
      // Claim it before reading, so that nobody can save in between
      const claimed = await ScraperStates.updateAsync(
        { hunt: huntId, token },
        { $set: { writer } },
      );
      if (claimed === 0) {
        throw new Meteor.Error(403, "Wrong token");
      }
      // A scraper never starts in live mode
      await pauseLiveScrapers({ hunt: huntId }, "The scraper restarted.");
      const saved = await ScraperStates.findOneAsync({ hunt: huntId, token });
      res.json({
        state: saved?.state ?? null,
        pauseReasons: saved?.pause?.reasons ?? null,
      });
    },
  }),
);

// PUT /hunts/:huntId/scraperState - save the state
scraperStates.put(
  "/:huntId/scraperState",
  parseBody,
  validatedHandler("PUT /hunts/:huntId/scraperState", {
    params: HuntParams,
    body: z.strictObject({ ...Credentials, state: nonEmptyString }),
    access: scraperUser,
    async run({ params: { huntId }, body: { token, writer, state } }, _, res) {
      const saved = await ScraperStates.updateAsync(
        { hunt: huntId, token, writer },
        { $set: { state } },
      );
      if (saved === 0) {
        throw new Meteor.Error(409, "Another scraper has loaded this since");
      }
      res.json({});
    },
  }),
);

// PUT /hunts/:huntId/scraperState/status - say whether live mode is on. The
// scraper repeats this after every check while it's on, so that we notice if it
// stops (see imports/server/scraperPauses.ts).
scraperStates.put(
  "/:huntId/scraperState/status",
  parseBody,
  validatedHandler("PUT /hunts/:huntId/scraperState/status", {
    params: HuntParams,
    body: z.strictObject({
      ...Credentials,
      status: z.discriminatedUnion("mode", [
        z.strictObject({ mode: z.literal("live") }),
        z.strictObject({
          mode: z.literal("paused"),
          reasons: nonEmptyString.array(),
        }),
        z.strictObject({ mode: z.literal("off") }),
      ]),
    }),
    access: scraperUser,
    async run({ params: { huntId }, body: { token, writer, status } }, _, res) {
      const now = new Date();
      const updated = await ScraperStates.updateAsync(
        { hunt: huntId, token, writer },
        {
          live: { $set: { liveAt: now }, $unset: { pause: 1 as const } },
          paused: {
            $set: {
              pause: {
                reasons: status.mode === "paused" ? status.reasons : [],
                since: now,
                dismissedBy: [],
              },
            },
            $unset: { liveAt: 1 as const },
          },
          off: { $unset: { liveAt: 1 as const, pause: 1 as const } },
        }[status.mode],
      );
      if (updated === 0) {
        throw new Meteor.Error(409, "Another scraper has loaded this since");
      }
      res.json({});
    },
  }),
);

export default scraperStates;
