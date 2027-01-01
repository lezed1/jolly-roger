import { Accounts } from "meteor/accounts-base";
import { DDP } from "meteor/ddp";
import { Random } from "meteor/random";
import { assert } from "chai";
import Bookmarks from "../../../../imports/lib/models/Bookmarks";
import type { MentionableRole } from "../../../../imports/lib/models/ChatMessages";
import ChatMessages from "../../../../imports/lib/models/ChatMessages";
import ChatNotifications from "../../../../imports/lib/models/ChatNotifications";
import EngagementRollups from "../../../../imports/lib/models/EngagementRollups";
import Hunts from "../../../../imports/lib/models/Hunts";
import MeteorUsers from "../../../../imports/lib/models/MeteorUsers";
import Puzzles from "../../../../imports/lib/models/Puzzles";
import ChatNotificationHooks from "../../../../imports/server/hooks/ChatNotificationHooks";
import Subscribers from "../../../../imports/server/models/Subscribers";
import resetDatabase from "../../../lib/resetDatabase";

const MINUTE = 60 * 1000;

describe("mentions of everyone on a puzzle", function () {
  let hunt: string;
  let puzzle: string;
  let otherPuzzle: string;
  let sender: string;

  const addUser = async (name: string) => {
    const user = await Accounts.createUserAsync({
      email: `${name.replaceAll(" ", ".")}@example.com`,
      password: "password",
    });
    await MeteorUsers.updateAsync(user, {
      $set: { displayName: name, hunts: [hunt] },
    });
    return user;
  };

  const addPuzzle = () =>
    Puzzles.insertAsync({
      hunt,
      title: "Group mentions test puzzle",
      answers: [],
      expectedAnswerCount: 1,
      createdBy: sender,
    });

  const open = (user: string, on = puzzle) =>
    Subscribers.insertAsync({
      server: Random.id(),
      connection: Random.id(),
      user,
      name: `puzzle:${on}`,
      context: { puzzle: on, hunt },
    });

  const edited = (user: string, minutesAgo: number, on = puzzle) => {
    const at = new Date(Date.now() - minutesAgo * MINUTE);
    return EngagementRollups.insertAsync({
      user,
      hunt,
      puzzle: on,
      lastActivity: at,
      last: { docEdit: at },
      count: { docEdit: 1 },
    });
  };

  const bookmarked = (user: string, on = puzzle) =>
    Bookmarks.insertAsync({ hunt, puzzle: on, user, createdBy: user });

  // The names of everyone who's notified, once for each notification
  const mention = async (roleId: MentionableRole) => {
    const message = await ChatMessages.insertAsync({
      hunt,
      puzzle,
      sender,
      content: {
        type: "message",
        children: [{ type: "role-mention", roleId }, { text: " hello" }],
      },
      timestamp: new Date(),
      createdBy: sender,
    });
    // Like in the method that sends messages
    await DDP._CurrentMethodInvocation.withValue({ userId: sender }, () =>
      ChatNotificationHooks.onChatMessageCreated!(message),
    );
    const notified = await ChatNotifications.find({ puzzle }).fetchAsync();
    return Promise.all(
      notified.map(async ({ user }) => {
        const { displayName } = (await MeteorUsers.findOneAsync(user))!;
        return displayName!;
      }),
    );
  };

  beforeEach(async function () {
    this.timeout(10000);
    await resetDatabase("group mentions");
    const creator = await Accounts.createUserAsync({
      email: "creator@example.com",
      password: "password",
    });
    hunt = await Hunts.insertAsync({
      name: "Group mentions test hunt",
      hasGuessQueue: true,
      createdBy: creator,
    });
    sender = await addUser("sender");
    puzzle = await addPuzzle();
    otherPuzzle = await addPuzzle();

    // Twice, like someone with two tabs
    const viewer = await addUser("viewer");
    await open(viewer);
    await open(viewer);
    await edited(await addUser("editor"), 2);
    await edited(await addUser("past editor"), 120);
    await bookmarked(await addUser("bookmarker"));

    // None of these should hear about it
    await open(sender);
    await edited(sender, 1);
    await bookmarked(sender);
    const elsewhere = await addUser("elsewhere");
    await open(elsewhere, otherPuzzle);
    await edited(elsewhere, 1, otherPuzzle);
    await bookmarked(elsewhere, otherPuzzle);
    const removed = await addUser("removed bookmark");
    await Bookmarks.destroyAsync(await bookmarked(removed));
    const left = await addUser("left the hunt");
    await open(left);
    await edited(left, 1);
    await bookmarked(left);
    await MeteorUsers.updateAsync(left, { $set: { hunts: [] } });
  });

  it("@here notifies people who have it open or are working on it", async function () {
    assert.sameMembers(await mention("here"), ["editor", "viewer"]);
  });

  it("@puzzle adds people who worked on it or bookmarked it", async function () {
    assert.sameMembers(await mention("puzzle"), [
      "bookmarker",
      "editor",
      "past editor",
      "viewer",
    ]);
  });

  it("@operator still only notifies operators", async function () {
    const operator = await addUser("operator");
    await MeteorUsers.updateAsync(operator, {
      $set: { roles: { [hunt]: ["operator"] } },
    });
    assert.sameMembers(await mention("operator"), ["operator"]);
  });
});
