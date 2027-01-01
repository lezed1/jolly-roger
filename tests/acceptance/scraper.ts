import http from "node:http";
import { Accounts } from "meteor/accounts-base";
import { Meteor } from "meteor/meteor";
import { assert } from "chai";
import APIKeys from "../../imports/lib/models/APIKeys";
import Hunts from "../../imports/lib/models/Hunts";
import MeteorUsers from "../../imports/lib/models/MeteorUsers";
import ScraperStates from "../../imports/server/models/ScraperStates";
import resetDatabase from "../lib/resetDatabase";
import { USER_EMAIL, USER_PASSWORD } from "./lib";

describe("scraper", function () {
  let userId: string;
  let huntId: string;
  let token: string;
  let standIn: http.Server | undefined;

  // Stands in for the scraper, and answers with the request that it got
  const startScraper = async () => {
    const server = http.createServer((req, res) => {
      let body = "";
      req.on("data", (chunk) => {
        body += chunk;
      });
      req.on("end", () => {
        const { method, url, headers } = req;
        res.setHeader("Content-Type", "application/json");
        res.end(JSON.stringify({ method, url, headers, body }));
      });
    });
    await new Promise<void>((resolve, reject) => {
      server.once("error", reject);
      server.listen(8765, "127.0.0.1", resolve);
    });
    standIn = server;
  };

  const request = (path: string, init: RequestInit = {}) =>
    fetch(Meteor.absoluteUrl(`scraper/${path}`), {
      redirect: "manual",
      ...init,
    });

  const logIn = (withToken = token) =>
    request(`${huntId}/login`, {
      method: "POST",
      body: new URLSearchParams({ token: withToken }),
    });

  const logInForCookie = async () => {
    const cookie = (await logIn()).headers.get("Set-Cookie");
    return cookie!.split(";")[0]!;
  };

  // Meteor's fetch turns this into an absolute URL
  const redirectPath = (response: Response) =>
    new URL(response.headers.get("Location")!, Meteor.absoluteUrl()).pathname;

  beforeEach(async function () {
    await resetDatabase("scraper");
    userId = await Accounts.createUserAsync({
      email: USER_EMAIL,
      password: USER_PASSWORD,
    });
    huntId = await Hunts.insertAsync({
      name: "Scraper test hunt",
      homepageUrl: "https://example.com/hunt",
      hasGuessQueue: true,
      createdBy: userId,
    });
    await MeteorUsers.updateAsync(userId, {
      $set: {
        displayName: "Zoë",
        hunts: [huntId],
        roles: { [huntId]: ["operator"] },
      },
    });
    const stampedToken = Accounts._generateStampedLoginToken();
    await Accounts._insertLoginToken(userId, stampedToken);
    token = stampedToken.token;
  });

  afterEach(async function () {
    const server = standIn;
    standIn = undefined;
    if (server) {
      server.closeAllConnections();
      await new Promise((resolve) => {
        server.close(resolve);
      });
    }
  });

  it("signs operators in with a cookie that only the scraper gets", async function () {
    const response = await logIn();
    assert.equal(response.status, 303);
    assert.equal(redirectPath(response), `/scraper/${huntId}/`);
    const cookie = response.headers.get("Set-Cookie")!;
    assert.include(cookie, `Path=/scraper/${huntId}`);
    assert.include(cookie, "HttpOnly");
    assert.include(cookie, "SameSite=Strict");
  });

  it("passes requests on, without the login token", async function () {
    await startScraper();
    const cookie = await logInForCookie();
    const response = await request(`${huntId}/api/undo?x=1`, {
      method: "POST",
      headers: {
        Cookie: cookie,
        "Content-Type": "application/json",
        "X-Hunt-Scraper": "1",
        "X-Jolly-Roger-User": "someone-else",
        "X-Jolly-Roger-State-Token": "made-up",
        "X-Jolly-Roger-Hunt-Site": "https://elsewhere.example.com",
      },
      body: '{"batch_ids":[]}',
    });
    assert.equal(response.status, 200);
    const received = await response.json();
    assert.equal(received.method, "POST");
    assert.equal(received.url, "/api/undo?x=1");
    assert.equal(received.body, '{"batch_ids":[]}');
    assert.equal(received.headers.host, "127.0.0.1:8765");
    assert.equal(received.headers["x-hunt-scraper"], "1");
    assert.equal(received.headers["x-jolly-roger-hunt"], huntId);
    assert.equal(
      decodeURIComponent(received.headers["x-jolly-roger-user"]),
      "Zoë",
    );
    assert.notEqual(received.headers["x-jolly-roger-state-token"], "made-up");
    assert.notProperty(received.headers, "cookie");
    assert.notInclude(JSON.stringify(received), token);
  });

  it("tells the scraper how to use Jolly Roger, with one API key", async function () {
    await startScraper();
    const headers = { Cookie: await logInForCookie() };
    const responses = await Promise.all(
      [1, 2, 3].map(() => request(`${huntId}/`, { headers })),
    );
    const keys = await APIKeys.find({ user: userId }).fetchAsync();
    assert.lengthOf(keys, 1);
    const states = await ScraperStates.find({ hunt: huntId }).fetchAsync();
    assert.lengthOf(states, 1);
    for (const response of responses) {
      const received = (await response.json()).headers;
      assert.equal(received["x-jolly-roger-url"], Meteor.absoluteUrl());
      assert.equal(received["x-jolly-roger-api-key"], keys[0]!.key);
      assert.equal(received["x-jolly-roger-state-token"], states[0]!.token);
      assert.equal(
        received["x-jolly-roger-hunt-site"],
        "https://example.com/hunt",
      );
    }
  });

  describe("saved state", function () {
    let apiKey: string;
    let stateToken: string;

    const call = (
      method: string,
      path: string,
      body: Record<string, unknown>,
      hunt = huntId,
    ) =>
      fetch(Meteor.absoluteUrl(`api/hunts/${hunt}/scraperState${path}`), {
        method,
        headers: {
          Authorization: `Bearer ${apiKey}`,
          "Content-Type": "application/json",
        },
        body: JSON.stringify({ token: stateToken, ...body }),
      });
    const load = (body: Record<string, unknown>) => call("POST", "/load", body);
    const save = (body: Record<string, unknown>) => call("PUT", "", body);

    beforeEach(async function () {
      await startScraper();
      const response = await request(`${huntId}/`, {
        headers: { Cookie: await logInForCookie() },
      });
      const { headers } = await response.json();
      apiKey = headers["x-jolly-roger-api-key"];
      stateToken = headers["x-jolly-roger-state-token"];
    });

    it("comes back after a restart, even when it's large", async function () {
      const first = await load({ writer: "first" });
      assert.equal(first.status, 200);
      assert.deepEqual(await first.json(), { state: null });
      const state = JSON.stringify({ history: "x".repeat(500_000) });
      assert.equal((await save({ writer: "first", state })).status, 200);
      const second = await load({ writer: "second" });
      assert.deepEqual(await second.json(), { state });
    });

    it("only lets the scraper that loaded it last save it", async function () {
      await load({ writer: "old" });
      await load({ writer: "new" });
      assert.equal((await save({ writer: "new", state: "new" })).status, 200);
      assert.equal((await save({ writer: "old", state: "old" })).status, 409);
      const saved = await ScraperStates.findOneAsync({ hunt: huntId });
      assert.equal(saved!.state, "new");
    });

    it("needs the scraper's token besides an API key", async function () {
      await load({ writer: "ours" });
      await save({ writer: "ours", state: "secret" });
      const wrong = await load({ writer: "ours", token: "wrong" });
      assert.equal(wrong.status, 403);
      assert.notInclude(await wrong.text(), "secret");
      assert.equal(
        (await save({ writer: "ours", token: "wrong", state: "x" })).status,
        409,
      );
    });

    it("turns away people who can't edit puzzles", async function () {
      await MeteorUsers.updateAsync(userId, { $unset: { roles: 1 } });
      assert.equal((await load({ writer: "ours" })).status, 401);
      assert.equal((await save({ writer: "ours", state: "x" })).status, 401);
    });
  });

  it("adds the trailing slash that relative links need", async function () {
    const response = await request(huntId, {
      headers: { Cookie: await logInForCookie() },
    });
    assert.equal(response.status, 302);
    assert.equal(redirectPath(response), `/scraper/${huntId}/`);
  });

  it("says so when the scraper isn't running", async function () {
    const response = await request(`${huntId}/`, {
      headers: { Cookie: await logInForCookie() },
    });
    assert.equal(response.status, 502);
  });

  it("turns away people who aren't signed in", async function () {
    await startScraper();
    assert.equal((await request(`${huntId}/`)).status, 401);
    assert.equal((await logIn("")).status, 401);
    assert.equal((await logIn("wrong")).status, 401);
  });

  it("turns away members who can't edit puzzles", async function () {
    await MeteorUsers.updateAsync(userId, { $unset: { roles: 1 } });
    const response = await logIn();
    assert.equal(response.status, 401);
    assert.isNull(response.headers.get("Set-Cookie"));
  });

  it("turns away operators of other hunts", async function () {
    const otherHuntId = await Hunts.insertAsync({
      name: "Other hunt",
      hasGuessQueue: true,
      createdBy: userId,
    });
    const cookie = await logInForCookie();
    const response = await request(`${otherHuntId}/`, {
      headers: { Cookie: cookie },
    });
    assert.equal(response.status, 401);
  });

  it("stops working after signing out or losing the role", async function () {
    await startScraper();
    const headers = { Cookie: await logInForCookie() };
    assert.equal((await request(`${huntId}/`, { headers })).status, 200);

    await MeteorUsers.updateAsync(userId, { $unset: { roles: 1 } });
    assert.equal((await request(`${huntId}/`, { headers })).status, 401);

    await MeteorUsers.updateAsync(userId, {
      $set: {
        roles: { [huntId]: ["operator"] },
        "services.resume.loginTokens": [],
      },
    });
    assert.equal((await request(`${huntId}/`, { headers })).status, 401);
  });
});
