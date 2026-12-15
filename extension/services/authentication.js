import { api } from "./api.js";
import { clearToken, getConfig, setConfig } from "../utils/storage.js";

export function normalizeServer(input) {
  let url;
  try { url = new URL(input.trim()); } catch { throw new Error("Enter the address of your ApplyFlow, e.g. https://applyflow.example.com"); }
  const local = ["localhost", "127.0.0.1", "[::1]"].includes(url.hostname);
  if (url.protocol !== "https:" && !(url.protocol === "http:" && local)) throw new Error("Use an https:// address (http is only allowed for localhost).");
  return url.origin;
}

// Must be called from a click in the popup: Chrome asks once for permission to reach this address.
export async function requestServerPermission(origin) {
  const origins = [origin + "/*"];
  if (await chrome.permissions.contains({ origins })) return true;
  return chrome.permissions.request({ origins });
}

export async function connect(serverInput, code) {
  const server = normalizeServer(serverInput);
  const token = code.trim();
  if (!/^afx_[A-Za-z0-9_-]{20,}$/.test(token)) throw new Error("Paste the connection code from ApplyFlow → Auto Apply (it starts with afx_).");
  await setConfig({ server, token });
  try {
    return await api("/api/ext/me");
  } catch (e) {
    await clearToken();
    throw e;
  }
}

export async function me() { return api("/api/ext/me"); }

export async function disconnect() {
  try { await api("/api/ext/logout", { method: "POST" }); } catch { /* already invalid or offline: forget it locally anyway */ }
  await clearToken();
}

export { getConfig };
