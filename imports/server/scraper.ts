import { Accounts } from "meteor/accounts-base";
import { Meteor } from "meteor/meteor";
import { WebApp } from "meteor/webapp";
import bodyParser from "body-parser";
import express from "express";
import HttpProxy from "http-proxy-3";
import Logger from "../Logger";
import MeteorUsers from "../lib/models/MeteorUsers";
import { primaryEmail } from "../lib/models/User";
import { huntAction, loggedIn } from "./access";
import expressAsyncWrapper from "./expressAsyncWrapper";

// Serves the hunt scraper (see hunt-scraper/README.md) at /scraper/:huntId/ to
// people who can add and delete puzzles in that hunt. The scraper has no login
// of its own, and only listens on this machine.
//
// Meteor keeps its login token in the browser's localStorage, so it doesn't
// come with ordinary page loads. Instead, the link to the scraper posts the
// token to us (see imports/client/openScraper.ts), and we keep it in a cookie
// that scripts can't read and that's only sent to the scraper. It's checked on
// every request, so access ends when someone signs out or loses their role.
const SCRAPER_URL = "http://127.0.0.1:8765";
const COOKIE = "jr_scraper";

async function authorize(token: unknown, huntId: string): Promise<Meteor.User> {
  const { user } = loggedIn(
    typeof token === "string" && token !== ""
      ? await MeteorUsers.findOneAsync({
          "services.resume.loginTokens.hashedToken":
            Accounts._hashLoginToken(token),
        })
      : undefined,
  );
  await huntAction("editPuzzles")(user, { huntId });
  await huntAction("deletePuzzles")(user, { huntId });
  return user;
}

function getCookie(req: express.Request): string | undefined {
  const prefix = `${COOKIE}=`;
  const cookie = req
    .get("Cookie")
    ?.split(/; */)
    .find((c) => c.startsWith(prefix));
  return cookie && decodeURIComponent(cookie.slice(prefix.length));
}

function handler(
  fn: (
    req: express.Request<{ huntId: string }>,
    res: express.Response,
  ) => Promise<void>,
): express.Handler {
  return expressAsyncWrapper(async (req, res) => {
    try {
      await fn(req as express.Request<{ huntId: string }>, res);
    } catch (error) {
      if (!(error instanceof Meteor.Error)) throw error;
      res
        .status(typeof error.error === "number" ? error.error : 403)
        .type("text")
        .send(
          "To use the scraper, open it from your hunt in Jolly Roger. You need to be able to add and delete puzzles in the hunt.",
        );
    }
  });
}

const proxy = HttpProxy.createProxyServer({
  target: SCRAPER_URL,
  changeOrigin: true,
});

const scraper = express();

scraper.post(
  "/:huntId/login",
  bodyParser.urlencoded({ extended: false }),
  handler(async (req, res) => {
    const { huntId } = req.params;
    const token = req.body?.token;
    await authorize(token, huntId);
    const path = `/scraper/${encodeURIComponent(huntId)}`;
    res.cookie(COOKIE, token, {
      httpOnly: true,
      sameSite: "strict",
      secure: Meteor.absoluteUrl().startsWith("https:"),
      path,
    });
    res.redirect(303, `${path}/`);
  }),
);

scraper.use(
  "/:huntId",
  handler(async (req, res) => {
    const { huntId } = req.params;
    const user = await authorize(getCookie(req), huntId);

    // The page's own links are relative, so they need the trailing slash
    if (req.originalUrl === req.baseUrl) {
      res.redirect(302, `${req.baseUrl}/`);
      return;
    }

    delete req.headers.cookie;
    delete req.headers.authorization;
    // These replace any that the browser sent
    req.headers["x-jolly-roger-hunt"] = huntId;
    req.headers["x-jolly-roger-user"] = encodeURIComponent(
      user.displayName ?? primaryEmail(user) ?? user._id,
    );
    proxy.web(req, res, {}, (error) => {
      Logger.warn("Couldn't reach the scraper", { error });
      if (!res.headersSent) {
        res.status(502).type("text").send("The scraper isn't running.");
      } else {
        res.end();
      }
    });
  }),
);

WebApp.handlers.use("/scraper", scraper);
