import { Meteor } from "meteor/meteor";
import Puzzles from "../../lib/models/Puzzles";
import destroyPuzzle from "../../methods/destroyPuzzle";
import { huntAction, loggedIn } from "../access";
import deletePuzzle from "../deletePuzzle";
import defineMethod from "./defineMethod";

defineMethod(destroyPuzzle, {
  async access(maybeUser, { puzzleId }) {
    const { user } = loggedIn(maybeUser);
    const puzzle = await Puzzles.findOneAsync(puzzleId);
    if (!puzzle) {
      throw new Meteor.Error(404, "Unknown puzzle id");
    }
    await huntAction("deletePuzzles")(user, { huntId: puzzle.hunt });
    return { user, puzzle };
  },
  async run({ replacedBy, copySheetsToReplacement }, { puzzle }) {
    await deletePuzzle(puzzle, { replacedBy, copySheetsToReplacement });
  },
});
