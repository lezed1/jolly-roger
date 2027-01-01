import z from "zod";
import TypedMethod from "./TypedMethod";

// Closes the notification about a pause for the current user. `since` says which
// pause they saw, in case there's been another.
export default new TypedMethod(
  "ScraperStates.methods.dismissPause",
  z.tuple([z.strictObject({ huntId: z.string(), since: z.date() })]),
  z.void(),
);
