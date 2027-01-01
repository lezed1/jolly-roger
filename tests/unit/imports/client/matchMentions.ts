import type { Meteor } from "meteor/meteor";
import { assert } from "chai";
import { matchMentions } from "../../../../imports/client/components/FancyEditor";

describe("matchMentions", () => {
  const users = [
    { _id: "theresa", displayName: "Theresa", createdAt: new Date(0) },
    { _id: "hereward", displayName: "Hereward", createdAt: new Date(0) },
  ] satisfies Meteor.User[];

  const matches = (text: string) =>
    matchMentions(users, text).map((m) =>
      m.type === "mention" ? m.user._id : `@${m.roleId}`,
    );

  it("puts people first while a name could still be theirs", () => {
    assert.deepEqual(matches("her"), ["hereward", "theresa", "@here"]);
  });

  it("puts a group first once all of its name is typed", () => {
    assert.deepEqual(matches("here"), ["@here", "hereward", "theresa"]);
  });

  it("finds each group", () => {
    assert.deepEqual(matches("op"), ["@operator"]);
    assert.deepEqual(matches("Puzzle"), ["@puzzle"]);
  });
});
