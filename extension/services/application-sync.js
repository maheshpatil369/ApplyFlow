import { api } from "./api.js";

export async function checkApplied(page) {
  const q = new URLSearchParams({ url: page.url || "", company: page.company || "", title: page.title || "" });
  return api(`/api/ext/applications/check?${q}`);
}

export async function saveRun(run) {
  return api("/api/ext/runs", { method: "POST", body: run });
}
