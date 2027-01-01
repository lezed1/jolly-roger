import dismissScraperPause from "../../methods/dismissScraperPause";
import { scraperUser } from "../access";
import ScraperStates from "../models/ScraperStates";
import defineMethod from "./defineMethod";

defineMethod(dismissScraperPause, {
  access: scraperUser,
  async run({ huntId, since }, { user }) {
    await ScraperStates.updateAsync(
      { hunt: huntId, "pause.since": since },
      { $addToSet: { "pause.dismissedBy": user._id } },
    );
  },
});
