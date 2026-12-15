import { clearToken, getConfig } from "../utils/storage.js";

export class AuthError extends Error { constructor(m) { super(m); this.name = "AuthError"; } }
export class ApiError extends Error { constructor(m) { super(m); this.name = "ApiError"; } }

// Every request carries the connection code as a bearer token; nothing is sent anywhere except your ApplyFlow server.
export async function api(path, { method = "GET", body, raw = false } = {}) {
  const { server, token } = await getConfig();
  if (!server || !token) throw new AuthError("Not connected");
  let res;
  try {
    res = await fetch(server + path, {
      method,
      headers: { Authorization: `Bearer ${token}`, Accept: raw ? "*/*" : "application/json", ...(body ? { "Content-Type": "application/json" } : {}) },
      body: body ? JSON.stringify(body) : undefined,
      credentials: "omit",
      cache: "no-store",
    });
  } catch {
    throw new ApiError("Can't reach ApplyFlow at " + server);
  }
  if (res.status === 401) { await clearToken(); throw new AuthError("The connection code is no longer valid — create a new one in ApplyFlow."); }
  if (!res.ok) {
    let detail = "";
    try { detail = (await res.json()).detail || ""; } catch { /* not JSON */ }
    throw new ApiError(detail || `ApplyFlow returned ${res.status}`);
  }
  return raw ? res : res.json();
}
