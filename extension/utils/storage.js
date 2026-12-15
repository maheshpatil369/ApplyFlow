// Connection settings live in chrome.storage.local (server address + connection code). Personal data fetched from
// ApplyFlow is kept only in chrome.storage.session (memory; cleared when the browser closes) and is not readable by
// web pages or content scripts.
export async function getConfig() {
  const { server = "", token = "" } = await chrome.storage.local.get(["server", "token"]);
  return { server, token };
}
export async function setConfig(cfg) { await chrome.storage.local.set(cfg); }
export async function clearToken() {
  await chrome.storage.local.remove("token");
  await chrome.storage.session.clear();
}
export async function sessionGet(key) { return (await chrome.storage.session.get(key))[key]; }
export async function sessionSet(key, value) { await chrome.storage.session.set({ [key]: value }); }
export async function sessionRemove(key) { await chrome.storage.session.remove(key); }
