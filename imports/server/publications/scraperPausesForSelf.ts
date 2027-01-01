import { Meteor } from "meteor/meteor";
import Logger from "../../Logger";
import Hunts from "../../lib/models/Hunts";
import MeteorUsers from "../../lib/models/MeteorUsers";
import { userHasPermissionForAction } from "../../lib/permission_stubs";
import scraperPausesForSelf, {
  SCRAPER_PAUSES_COLLECTION,
} from "../../lib/publications/scraperPausesForSelf";
import { loggedIn } from "../access";
import type { ScraperStateType } from "../models/ScraperStates";
import ScraperStates from "../models/ScraperStates";
import type { SubSubscription } from "../PublicationMerger";
import PublicationMerger from "../PublicationMerger";
import definePublication from "./definePublication";
import publishCursor from "./publishCursor";

const USER_FIELDS = { projection: { hunts: 1, roles: 1 } };

definePublication(scraperPausesForSelf, {
  access: loggedIn,
  async run({ user: { _id: userId } }) {
    const merger = new PublicationMerger(this);
    let current: SubSubscription | undefined;

    const publishFor = async (user: Pick<Meteor.User, "hunts" | "roles">) => {
      const hunts = await Hunts.find({
        _id: { $in: user.hunts ?? [] },
      }).fetchAsync();
      const allowed = hunts.filter(
        (hunt) =>
          userHasPermissionForAction(user, hunt, "editPuzzles") &&
          userHasPermissionForAction(user, hunt, "deletePuzzles"),
      );
      const next = merger.newSub();
      await publishCursor<ScraperStateType>(
        next,
        SCRAPER_PAUSES_COLLECTION,
        ScraperStates.find(
          {
            hunt: { $in: allowed.map(({ _id }) => _id) },
            pause: { $exists: true },
          },
          // Anything else in here is only for the scraper
          { projection: { hunt: 1, pause: 1 } },
        ),
        ({ pause, ...fields }) => {
          if (!pause) return fields;
          const { dismissedBy, ...rest } = pause;
          return {
            ...fields,
            pause: { ...rest, dismissed: dismissedBy.includes(userId) },
          } as unknown as Partial<ScraperStateType>;
        },
      );
      if (current) merger.removeSub(current);
      current = next;
    };

    const user = await MeteorUsers.findOneAsync(userId, USER_FIELDS);
    if (user) await publishFor(user);

    // One at a time, so that the latest roles win
    let queue = Promise.resolve();
    const watch = await MeteorUsers.find(userId, USER_FIELDS).observeAsync({
      changed: (changed) => {
        queue = queue
          .then(() => publishFor(changed))
          .catch((error) => {
            Logger.error("Error republishing scraper pauses", {
              error,
              user: userId,
            });
            this.error(error instanceof Error ? error : new Meteor.Error(500));
          });
      },
    });
    this.onStop(() => watch.stop());
    this.ready();
    return undefined;
  },
});
