import { Accounts } from "meteor/accounts-base";

// Opens the hunt scraper in a new tab, signed in as the current user. See
// imports/server/scraper.ts for how that works.
export default function openScraper(huntId: string) {
  const form = document.createElement("form");
  form.method = "post";
  form.action = `/scraper/${huntId}/login`;
  form.target = "_blank";

  const input = document.createElement("input");
  input.type = "hidden";
  input.name = "token";
  input.value = Accounts._storedLoginToken() ?? "";
  form.append(input);

  document.body.append(form);
  form.submit();
  form.remove();
}
