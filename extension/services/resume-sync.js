import { api } from "./api.js";

export async function recommendResume(page) {
  return api("/api/ext/resumes/recommend", { method: "POST", body: { job_title: page.title || "", job_text: page.description || "" } });
}

// The PDF is downloaded by the extension (never by the page) and handed to the content script as bytes.
export async function fetchResume(id) {
  const res = await api(`/api/ext/resumes/${id}/file`, { raw: true });
  const buf = new Uint8Array(await res.arrayBuffer());
  let bin = "";
  for (let i = 0; i < buf.length; i += 0x8000) bin += String.fromCharCode.apply(null, buf.subarray(i, i + 0x8000));
  const name = (res.headers.get("X-Filename") || "resume.pdf").replace(/[^\w.\- ]+/g, "_");
  return { name, mime: res.headers.get("Content-Type") || "application/pdf", b64: btoa(bin) };
}
