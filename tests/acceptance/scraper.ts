import http from "node:http";
import { Accounts } from "meteor/accounts-base";
import { Meteor } from "meteor/meteor";
import { assert } from "chai";
import APIKeys from "../../imports/lib/models/APIKeys";
import Hunts from "../../imports/lib/models/Hunts";
import MeteorUsers from "../../imports/lib/models/MeteorUsers";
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
    for (const response of responses) {
      const received = (await response.json()).headers;
      assert.equal(received["x-jolly-roger-url"], Meteor.absoluteUrl());
      assert.equal(received["x-jolly-roger-api-key"], keys[0]!.key);
      assert.equal(
        received["x-jolly-roger-hunt-site"],
        "https://example.com/hunt",
      );
    }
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
