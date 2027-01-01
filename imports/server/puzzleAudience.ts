import Bookmarks from "../lib/models/Bookmarks";
import EngagementRollups from "../lib/models/EngagementRollups";
import { MAX_ENGAGEMENT_WINDOW_MS } from "./interpretEngagement";
import Subscribers from "./models/Subscribers";

// Who has a puzzle open or is working on it. Unlike in interpretEngagement,
// people can be working on a puzzle that they don't have open here, such as
// when they have its spreadsheet open by itself.
export async function usersOnPuzzle(puzzleId: string): Promise<Set<string>> {
  const cutoff = new Date(Date.now() - MAX_ENGAGEMENT_WINDOW_MS);
  const [viewers, working] = await Promise.all([
    Subscribers.find({ name: `puzzle:${puzzleId}` }).mapAsync((s) => s.user),
    EngagementRollups.find({
      puzzle: puzzleId,
      lastActivity: { $gte: cutoff },
    }).mapAsync((r) => r.user),
  ]);
  return new Set([...viewers, ...working]);
}

// Who has a puzzle open, ever worked on it, or bookmarked it
export async function usersInterestedInPuzzle(
  puzzleId: string,
): Promise<Set<string>> {
  const [present, worked, bookmarked] = await Promise.all([
    usersOnPuzzle(puzzleId),
    EngagementRollups.find({ puzzle: puzzleId }).mapAsync((r) => r.user),
    Bookmarks.find({ puzzle: puzzleId }).mapAsync((b) => b.user),
  ]);
  return new Set([...present, ...worked, ...bookmarked]);
}
