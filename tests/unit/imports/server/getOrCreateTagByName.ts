import { Accounts } from "meteor/accounts-base";
import { DDP } from "meteor/ddp";
import { assert } from "chai";
import Hunts from "../../../../imports/lib/models/Hunts";
import Tags from "../../../../imports/lib/models/Tags";
import getOrCreateTagByName from "../../../../imports/server/getOrCreateTagByName";
import resetDatabase from "../../../lib/resetDatabase";

describe("getOrCreateTagByName", function () {
  this.timeout(10000);

  it("makes each tag once when several puzzles need it at the same time", async function () {
    await resetDatabase("getOrCreateTagByName");
    const user = await Accounts.createUserAsync({
      email: "tags@example.com",
      password: "password",
    });
    const hunt = await Hunts.insertAsync({
      name: "Tag test hunt",
      hasGuessQueue: true,
      createdBy: user,
    });
    const names = ["group:new", "is:meta", "meta-for:new"];
    const ids = await DDP._CurrentMethodInvocation.withValue(
      { userId: user },
      () =>
        Promise.all(
          Array.from({ length: 5 }, () =>
            Promise.all(names.map((name) => getOrCreateTagByName(hunt, name))),
          ),
        ),
    );
    const tags = await Tags.find({ hunt }).fetchAsync();
    assert.sameMembers(
      tags.map(({ name }) => name),
      names,
    );
    for (const row of ids) assert.deepEqual(row, ids[0]);
  });
});
