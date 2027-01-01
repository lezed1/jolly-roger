import { Meteor } from "meteor/meteor";
import Flags from "../Flags";
import Documents from "../lib/models/Documents";
import type { PuzzleType } from "../lib/models/Puzzles";
import Puzzles from "../lib/models/Puzzles";
import { copySheets, makeReadOnly } from "./gdrive";

// Soft-deletes a puzzle and makes its document read-only. Callers are
// responsible for checking that the user is allowed to do this.
export default async function deletePuzzle(
  puzzle: PuzzleType,
  {
    replacedBy,
    copySheetsToReplacement = false,
  }: { replacedBy?: string; copySheetsToReplacement?: boolean } = {},
): Promise<void> {
  const puzzleId = puzzle._id;
  const document = await Documents.findOneAsync({ puzzle: puzzleId });

  if (replacedBy) {
    const replacedByPuzzle = await Puzzles.findOneAsync(replacedBy);
    if (!replacedByPuzzle || replacedByPuzzle.hunt !== puzzle.hunt) {
      throw new Meteor.Error(400, "Invalid replacement puzzle");
    }

    if (copySheetsToReplacement) {
      const otherDocument = await Documents.findOneAsync({
        puzzle: replacedBy,
      });

      if (!document) {
        throw new Meteor.Error(
          400,
          "Invalid puzzle document when copy is requested",
        );
      }

      if (!otherDocument) {
        throw new Meteor.Error(
          400,
          "Invalid replacement puzzle document when copy is requested",
        );
      }

      // because the process of copying sheets may be slow, append [DELETING]
      // to the title to indicate the state
      await Puzzles.updateAsync(puzzleId, {
        $set: {
          title: `${puzzle.title} [DELETING]`,
        },
      });
      await copySheets(document._id, otherDocument._id);
    }
  }

  await Puzzles.updateAsync(puzzleId, {
    $set: {
      replacedBy,
      deleted: true,
      title: puzzle.title,
    },
  });

  if (await Flags.activeAsync("disable.google")) {
    return;
  }

  if (await Flags.activeAsync("disable.gdrive_permissions")) {
    return;
  }

  if (document) {
    await makeReadOnly(document.value.id);
  }
}
