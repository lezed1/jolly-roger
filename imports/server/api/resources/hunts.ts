import { Meteor } from "meteor/meteor";
import bodyParser from "body-parser";
import express from "express";
import z from "zod";
import type { HuntType } from "../../../lib/models/Hunts";
import Hunts from "../../../lib/models/Hunts";
import Puzzles from "../../../lib/models/Puzzles";
import type { TagType } from "../../../lib/models/Tags";
import Tags from "../../../lib/models/Tags";
import { CreatePuzzleArgs } from "../../../methods/createPuzzle";
import { huntAction, huntMember, loggedIn } from "../../access";
import addPuzzle from "../../addPuzzle";
import deletePuzzle from "../../deletePuzzle";
import validatedHandler from "../validatedHandler";

const hunts = express.Router();
hunts.use(bodyParser.json());

const HuntParams = z.strictObject({ huntId: z.string() });
const PuzzleParams = z.strictObject({
  huntId: z.string(),
  puzzleId: z.string(),
});

// GET /hunts - list all hunts
hunts.get(
  "/",
  validatedHandler("GET /hunts", {
    params: z.strictObject({}),
    access: loggedIn,
    async run(_, { user }, res) {
      const userHunts = await Hunts.find(
        { _id: { $in: user.hunts ?? [] } },
        { sort: { createdAt: -1 } },
      ).mapAsync((hunt) => renderHunt(hunt));
      res.json({
        hunts: userHunts,
      });
    },
  }),
);

// GET /hunts/:huntId/tags - list tags for a hunt
hunts.get(
  "/:huntId/tags",
  validatedHandler("GET /hunts/:huntId/tags", {
    params: HuntParams,
    access: huntMember,
    async run({ params: { huntId } }, _, res) {
      const huntTags = Tags.find({ hunt: huntId });
      res.json({
        tags: await huntTags.mapAsync((tag: TagType) => tag.name),
      });
    },
  }),
);

// GET /hunts/:huntId/puzzles - list a hunt's puzzles, leaving out deleted ones
hunts.get(
  "/:huntId/puzzles",
  validatedHandler("GET /hunts/:huntId/puzzles", {
    params: HuntParams,
    access: huntMember,
    async run({ params: { huntId } }, _, res) {
      const tagNames = new Map(
        await Tags.find({ hunt: huntId }).mapAsync(
          (tag: TagType) => [tag._id, tag.name] as const,
        ),
      );
      const puzzles = await Puzzles.find({ hunt: huntId }).mapAsync(
        ({ _id, title, url, tags, answers }) => ({
          _id,
          title,
          url,
          tags: tags.flatMap((tagId) => tagNames.get(tagId) ?? []),
          answers,
        }),
      );
      res.json({ puzzles });
    },
  }),
);

// POST /hunts/:huntId/puzzles - create a new puzzle
hunts.post(
  "/:huntId/puzzles",
  validatedHandler("POST /hunts/:huntId/puzzles", {
    params: HuntParams,
    body: CreatePuzzleArgs.omit({ huntId: true }),
    access: huntAction("editPuzzles"),
    async run({ params: { huntId }, body }, _, res) {
      const id = await addPuzzle({ ...body, huntId });
      res.json({
        id,
      });
    },
  }),
);

// DELETE /hunts/:huntId/puzzles/:puzzleId - delete a puzzle. Like deleting it
// in the web interface, this can be undone from the hunt's deleted puzzles.
hunts.delete(
  "/:huntId/puzzles/:puzzleId",
  validatedHandler("DELETE /hunts/:huntId/puzzles/:puzzleId", {
    params: PuzzleParams,
    access: huntAction("deletePuzzles"),
    async run({ params: { huntId, puzzleId } }, _, res) {
      const puzzle = await Puzzles.findOneAsync({
        _id: puzzleId,
        hunt: huntId,
      });
      if (!puzzle) {
        throw new Meteor.Error(404, "Unknown puzzle id");
      }
      await deletePuzzle(puzzle);
      res.json({ id: puzzleId });
    },
  }),
);

const renderHunt = function renderHunt(hunt: HuntType) {
  return {
    _id: hunt._id,
    name: hunt.name,
  };
};

export default hunts;
