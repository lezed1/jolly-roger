import { setTimeout } from "node:timers/promises";
import { assert } from "chai";
import withLock from "../../../../imports/server/withLock";
import resetDatabase from "../../../lib/resetDatabase";

describe("withLock", function () {
  this.timeout(60000);

  it("lets one in at a time, and wakes the next one when it's done", async function () {
    await resetDatabase("withLock");
    for (let round = 0; round < 25; round++) {
      const inside = new Set<string>();
      const started = Date.now();
      await Promise.all(
        Array.from({ length: 15 }, (_, i) => {
          const name = `test${i % 3}:${round}`;
          return withLock(name, async () => {
            assert.isFalse(inside.has(name));
            inside.add(name);
            await setTimeout(Math.random() * 3);
            inside.delete(name);
          });
        }),
      );
      // Missing that a lock was released means waiting 10 seconds for it
      assert.isBelow(Date.now() - started, 5000, `round ${round}`);
    }
  });
});
