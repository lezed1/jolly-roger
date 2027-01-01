import { Accounts } from "meteor/accounts-base";
import { Meteor } from "meteor/meteor";
import { Random } from "meteor/random";
import { assert } from "chai";
import { GLOBAL_SCOPE } from "../../imports/lib/isAdmin";
import APIKeys from "../../imports/lib/models/APIKeys";
import Hunts from "../../imports/lib/models/Hunts";
import MeteorUsers from "../../imports/lib/models/MeteorUsers";
import Puzzles from "../../imports/lib/models/Puzzles";
import Tags from "../../imports/lib/models/Tags";
import resetDatabase from "../lib/resetDatabase";
import { USER_EMAIL, USER_PASSWORD } from "./lib";

describe("API", function () {
  let key: string;
  let huntId: string;

  const request = (path: string, init: RequestInit = {}) => {
    const headers = new Headers(init.headers);
    headers.set("Authorization", `Bearer ${key}`);
    return fetch(Meteor.absoluteUrl(`api/${path}`), { ...init, headers });
  };

  const postPuzzle = (body: unknown) =>
    request(`hunts/${huntId}/puzzles`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    });

  const puzzle = {
    title: "API puzzle",
    tags: ["from-api"],
    expectedAnswerCount: 1,
    docType: "spreadsheet",
  };

  beforeEach(async function () {
    await resetDatabase("API");
    const userId = await Accounts.createUserAsync({
      email: USER_EMAIL,
      password: USER_PASSWORD,
    });
    huntId = await Hunts.insertAsync({
      name: "API test hunt",
      hasGuessQueue: true,
      createdBy: userId,
    });
    await MeteorUsers.updateAsync(userId, {
      $set: { hunts: [huntId], roles: { [GLOBAL_SCOPE]: ["admin"] } },
    });
    key = Random.id(32);
    await APIKeys.insertAsync({ user: userId, key, createdBy: userId });
  });

  it("looks up users by email", async function () {
    const found = await request(`users/${encodeURIComponent(USER_EMAIL)}`);
    assert.equal(found.status, 200);
    assert.equal((await found.json()).primaryEmail, USER_EMAIL);

    const missing = await request("users/nobody@example.com");
    assert.equal(missing.status, 404);
  });

  it("creates puzzles and lists their tags", async function () {
    const created = await postPuzzle({
      ...puzzle,
      url: "https://example.com/puzzle",
      completedWithNoAnswer: false,
    });
    assert.equal(created.status, 200);
    const { id } = await created.json();
    assert.deepInclude(await Puzzles.findOneAsync(id), {
      hunt: huntId,
      title: puzzle.title,
      url: "https://example.com/puzzle",
    });

    const tags = await request(`hunts/${huntId}/tags`);
    assert.equal(tags.status, 200);
    assert.deepEqual(await tags.json(), { tags: puzzle.tags });
  });

  it("only lets users who can edit puzzles create them", async function () {
    await MeteorUsers.updateAsync({}, { $unset: { roles: 1 } });

    const response = await postPuzzle(puzzle);
    assert.equal(response.status, 401);
    assert.equal(await Puzzles.find().countAsync(), 0);
  });

  it("rejects a puzzle with a duplicate URL", async function () {
    const body = { ...puzzle, url: "https://example.com/puzzle" };
    assert.equal((await postPuzzle(body)).status, 200);

    const duplicate = await postPuzzle(body);
    assert.equal(duplicate.status, 409);
    assert.equal(await Puzzles.find().countAsync(), 1);
  });

  it("lists the hunt's puzzles, without deleted ones", async function () {
    const body = { ...puzzle, url: "https://example.com/puzzle" };
    const { id } = await (await postPuzzle(body)).json();
    const other = await (await postPuzzle(puzzle)).json();
    await Puzzles.updateAsync(other.id, { $set: { deleted: true } });

    const response = await request(`hunts/${huntId}/puzzles`);
    assert.equal(response.status, 200);
    assert.deepEqual(await response.json(), {
      puzzles: [
        {
          _id: id,
          title: puzzle.title,
          url: body.url,
          tags: puzzle.tags,
          answers: [],
        },
      ],
    });
  });

  it("deletes puzzles, after which their URL can be used again", async function () {
    const body = { ...puzzle, url: "https://example.com/puzzle" };
    const { id } = await (await postPuzzle(body)).json();
    const destroy = () =>
      request(`hunts/${huntId}/puzzles/${id}`, { method: "DELETE" });

    assert.equal((await destroy()).status, 200);
    assert.isUndefined(await Puzzles.findOneAsync(id));
    assert.isDefined(await Puzzles.findOneDeletedAsync(id));
    assert.equal((await destroy()).status, 404);
    assert.equal((await postPuzzle(body)).status, 200);
  });

  it("only deletes puzzles through the hunt they are in", async function () {
    const { id } = await (await postPuzzle(puzzle)).json();
    const otherHuntId = await Hunts.insertAsync({
      name: "Other hunt",
      hasGuessQueue: true,
      createdBy: (await MeteorUsers.findOneAsync({}))!._id,
    });

    const response = await request(`hunts/${otherHuntId}/puzzles/${id}`, {
      method: "DELETE",
    });
    assert.equal(response.status, 404);
    assert.isDefined(await Puzzles.findOneAsync(id));
  });

  it("only lets users who can delete puzzles delete them", async function () {
    const { id } = await (await postPuzzle(puzzle)).json();
    await MeteorUsers.updateAsync({}, { $unset: { roles: 1 } });

    const response = await request(`hunts/${huntId}/puzzles/${id}`, {
      method: "DELETE",
    });
    assert.equal(response.status, 401);
    assert.isDefined(await Puzzles.findOneAsync(id));
  });

  const { title: _title, ...untitled } = puzzle;
  for (const [description, body] of [
    ["a missing field", untitled],
    ["a field of the wrong type", { ...puzzle, expectedAnswerCount: "1" }],
    ["an unknown docType", { ...puzzle, docType: "presentation" }],
    ["an unrecognized field", { ...puzzle, expectedAnswers: 1 }],
    ["a huntId in the body", { ...puzzle, huntId: "other" }],
  ] as const) {
    it(`rejects a puzzle with ${description}`, async function () {
      const response = await postPuzzle(body);
      assert.equal(response.status, 400);
      assert.equal(await Puzzles.find().countAsync(), 0);
      assert.equal(await Tags.find().countAsync(), 0);
    });
  }

  it("rejects a puzzle without a JSON body", async function () {
    const response = await request(`hunts/${huntId}/puzzles`, {
      method: "POST",
    });
    assert.equal(response.status, 400);
  });
});
