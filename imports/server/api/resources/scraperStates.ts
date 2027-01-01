import { Meteor } from "meteor/meteor";
import bodyParser from "body-parser";
import express from "express";
import z from "zod";
import { nonEmptyString } from "../../../lib/typedModel/customTypes";
import { huntAction } from "../../access";
import ScraperStates from "../../models/ScraperStates";
import validatedHandler from "../validatedHandler";

// Where the hunt scraper keeps its state. Besides an API key, these need the
// token that we only give to the scraper.
const scraperStates = express.Router();

const HuntParams = z.strictObject({ huntId: z.string() });
const Credentials = { token: nonEmptyString, writer: nonEmptyString };

// It has every puzzle and its history in it, which can be more than the default
// limit of 100 kB
const parseBody = bodyParser.json({ limit: "10mb" });

// The same as for opening the scraper
const access = async (
  user: Meteor.User | undefined,
  params: { huntId: string },
) => {
  await huntAction("editPuzzles")(user, params);
  return huntAction("deletePuzzles")(user, params);
};

// POST /hunts/:huntId/scraperState/load - get the state, and become the only one
// that can save it
scraperStates.post(
  "/:huntId/scraperState/load",
  parseBody,
  validatedHandler("POST /hunts/:huntId/scraperState/load", {
    params: HuntParams,
    body: z.strictObject(Credentials),
    access,
    async run({ params: { huntId }, body: { token, writer } }, _, res) {
      // Claim it before reading, so that nobody can save in between
      const claimed = await ScraperStates.updateAsync(
        { hunt: huntId, token },
        { $set: { writer } },
      );
      if (claimed === 0) {
        throw new Meteor.Error(403, "Wrong token");
      }
      const saved = await ScraperStates.findOneAsync({ hunt: huntId, token });
      res.json({ state: saved?.state ?? null });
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
    access,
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

export default scraperStates;
