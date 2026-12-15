import { api, AuthError } from "./api.js";
import { sessionGet, sessionSet } from "../utils/storage.js";

// Always fetched fresh when the popup opens, so a change made in the dashboard is used immediately.
export async function getProfile() {
  try {
    const data = await api("/api/ext/profile");
    await sessionSet("profile", data);
    return data;
  } catch (e) {
    const cached = await sessionGet("profile");
    if (cached && !(e instanceof AuthError)) return { ...cached, stale: true };
    throw e;
  }
}
