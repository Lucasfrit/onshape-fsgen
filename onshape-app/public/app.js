// The panel shown inside Onshape (an Element right panel extension of a Part Studio).
// Onshape opens it with ?documentId=…&workspaceId=…&wvm=w&elementId=… (see README.md for the action URL).
import { insertBundle, validateBundle } from "./inserter.js";

const $ = (id) => document.getElementById(id);
const params = new URLSearchParams(location.search);
const ctx = {
  did: params.get("documentId") || "",
  wid: params.get("workspaceId") || "",
  eid: params.get("elementId") || "",
  wvm: params.get("wvm") || "w",
};
const ID = /^[0-9a-f]{24}$/;
const contextOk = ID.test(ctx.did) && ID.test(ctx.wid) && ID.test(ctx.eid) && ctx.wvm === "w";

let token = null; // {value, expires}
let bundle = null;
let busy = false;

function el(tag, attrs = {}, ...children) {
  const e = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) e.setAttribute(k, v);
  for (const c of children) e.append(c);
  return e;
}

// ------------------------------------------------------------------------------------------------ context

function showContext() {
  const box = $("context");
  box.replaceChildren();
  if (contextOk) {
    box.append(el("span", { class: "ok" }, "Part Studio found."), " Features are added at the rollback bar (the end of the tree).");
  } else if (ctx.wvm !== "w" && ctx.did) {
    box.append(el("span", { class: "err" }, "This is a version, which can't be changed."), " Open the workspace and try again.");
  } else {
    box.append(el("span", { class: "err" }, "Open this panel from a Part Studio."), " The page did not get a document, workspace and element.");
  }
}

// ------------------------------------------------------------------------------------------------ sign-in

function takeTokenFromFragment() {
  if (!location.hash.includes("access_token=")) return;
  const h = new URLSearchParams(location.hash.slice(1));
  setToken(h.get("access_token"), Number(h.get("expires_in")) || 3600);
  history.replaceState(null, "", location.pathname + location.search); // drop the token from the address
}

function setToken(value, expiresIn) {
  if (!value) return;
  token = { value, expires: Date.now() + (expiresIn - 60) * 1000 };
  try {
    sessionStorage.setItem("fsgen-token", JSON.stringify(token));
  } catch {
    /* storage blocked in this frame: keep it in memory only */
  }
  showAuth();
}

function loadToken() {
  try {
    const t = JSON.parse(sessionStorage.getItem("fsgen-token") || "null");
    if (t && t.value && t.expires > Date.now()) token = t;
  } catch {
    /* ignore */
  }
}

function signedIn() {
  return token && token.expires > Date.now();
}

function showAuth() {
  const s = $("auth-status");
  if (signedIn()) {
    const min = Math.max(1, Math.round((token.expires - Date.now()) / 60000));
    s.replaceChildren(el("span", { class: "ok" }, "Signed in"), ` (for ${min} more min).`);
    $("signin").textContent = "Sign in again";
  } else {
    s.textContent = "Not signed in.";
    $("signin").textContent = "Sign in with Onshape";
  }
  updateInsert();
}

function randomNonce() {
  const b = new Uint8Array(18);
  crypto.getRandomValues(b);
  return btoa(String.fromCharCode(...b)).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
}

// On localhost (a `wrangler dev` test) the browser blocks Onshape's sign-in page from sending the frame back to a
// local address ("a public page ... connect to devices or servers on your local network"), so sign in in a window.
const LOCAL = ["localhost", "127.0.0.1", "[::1]"].includes(location.hostname);

let popupNonce = null;
let pollTimer = null;

function signInPopup() {
  popupNonce = randomNonce();
  window.open(`/auth/start?mode=popup&nonce=${popupNonce}`, "fsgen-signin", "width=520,height=680");
  // the popup normally messages us; if the browser cut that link, collect the token from the worker
  clearInterval(pollTimer);
  const nonce = popupNonce;
  const until = Date.now() + 3 * 60 * 1000;
  pollTimer = setInterval(async () => {
    if (popupNonce !== nonce || Date.now() > until) return clearInterval(pollTimer);
    try {
      const r = await fetch(`/auth/poll?nonce=${nonce}`, { cache: "no-store" });
      if (!r.ok) return;
      const t = await r.json();
      popupNonce = null;
      clearInterval(pollTimer);
      setToken(t.accessToken, Number(t.expiresIn) || 3600);
    } catch {
      /* keep trying until the window closes or time runs out */
    }
  }, 1500);
}

$("signin").addEventListener("click", () => {
  if (LOCAL) return signInPopup();
  location.href = `/auth/start?mode=frame&return=${encodeURIComponent(location.search.slice(1))}`;
});

$("signin-popup").addEventListener("click", (ev) => {
  ev.preventDefault();
  signInPopup();
});
if (LOCAL) $("signin-hint").hidden = true;

window.addEventListener("message", (ev) => {
  if (ev.origin !== location.origin) return;
  const m = ev.data;
  if (!m || m.type !== "fsgen-auth" || !popupNonce || m.nonce !== popupNonce) return;
  popupNonce = null;
  clearInterval(pollTimer);
  setToken(m.accessToken, Number(m.expiresIn) || 3600);
});

// ------------------------------------------------------------------------------------------------ bundle

function showBundle(text, source) {
  const summary = $("summary");
  const messages = $("messages");
  summary.replaceChildren();
  messages.replaceChildren();
  bundle = null;
  let parsed;
  try {
    parsed = JSON.parse(text);
  } catch (e) {
    messages.append(el("li", { class: "err" }, `${source} is not valid JSON: ${e.message}`));
    updateInsert();
    return;
  }
  const v = validateBundle(parsed);
  if (v.summary) {
    const s = v.summary;
    const rows = [
      ["Part", s.name],
      ["Features", `${s.features} (${s.sketches} sketches${s.faceSketches ? `, ${s.faceSketches} on part faces` : ""})`],
      ["Variables", s.variables ? `${s.variables}, in a new Variable Studio` : "none"],
      ["Local volume", s.localVolume === null ? "not given" : `${s.localVolume} mm³`],
      ["Made by", s.generator || "unknown"],
      ["FeatureScript", s.featureScriptVersion || "not given"],
    ];
    summary.append(el("table", {}, ...rows.map(([k, val]) => el("tr", {}, el("td", {}, k), el("td", {}, String(val))))));
  }
  for (const e of v.errors) messages.append(el("li", { class: "err" }, e));
  for (const w of v.warnings) messages.append(el("li", { class: "warn" }, w));
  if (!v.errors.length) bundle = parsed;
  updateInsert();
}

async function readFile(file) {
  if (!file) return;
  if (file.size > 20 * 1024 * 1024) {
    $("messages").replaceChildren(el("li", { class: "err" }, "The file is larger than 20 MB; that is not a bundle."));
    return;
  }
  showBundle(await file.text(), file.name);
}

$("file").addEventListener("change", (ev) => readFile(ev.target.files[0]));
const drop = $("drop");
drop.addEventListener("dragover", (ev) => {
  ev.preventDefault();
  drop.classList.add("over");
});
drop.addEventListener("dragleave", () => drop.classList.remove("over"));
drop.addEventListener("drop", (ev) => {
  ev.preventDefault();
  drop.classList.remove("over");
  readFile(ev.dataTransfer.files[0]);
});
$("paste-load").addEventListener("click", () => showBundle($("paste").value, "The pasted text"));

// ------------------------------------------------------------------------------------------------ insert

function updateInsert() {
  $("insert").disabled = busy || !bundle || !signedIn() || !contextOk;
}

class ApiError extends Error {}

const api = {
  async request(method, path, body, query) {
    for (let attempt = 0; attempt < 5; attempt++) {
      const qs = query ? `?${new URLSearchParams(query)}` : "";
      const r = await fetch(`/api/v10/${path}${qs}`, {
        method,
        headers: { authorization: `Bearer ${token.value}`, ...(body !== undefined ? { "content-type": "application/json" } : {}) },
        body: body !== undefined ? JSON.stringify(body) : undefined,
      });
      if (r.status === 429) {
        const wait = Number(r.headers.get("retry-after")) || 2 ** attempt;
        if (wait > 30) throw new ApiError(`Onshape's rate limit for this kind of request is used up; try again in ${Math.ceil(wait / 60)} min.`);
        await new Promise((res) => setTimeout(res, wait * 1000));
        continue;
      }
      if (r.status === 401) {
        token = null;
        showAuth();
        throw new ApiError("The sign-in has expired. Sign in again; features already added stay in the tree.");
      }
      const text = await r.text();
      if (!r.ok) throw new ApiError(`${method} ${path.split("/")[0]}… → ${r.status}: ${text.slice(0, 400)}`);
      return text ? JSON.parse(text) : null;
    }
    throw new ApiError("Onshape kept answering 'too many requests'.");
  },
  post(path, body, query) {
    return this.request("POST", path, body, query);
  },
  get(path, query) {
    return this.request("GET", path, undefined, query);
  },
};

$("insert").addEventListener("click", async () => {
  if (!bundle || busy) return;
  busy = true;
  updateInsert();
  const log = $("log");
  const result = $("result");
  log.textContent = "";
  result.replaceChildren();
  const res = await insertBundle(bundle, api, ctx, (line) => {
    log.textContent += `${line}\n`;
    log.scrollTop = log.scrollHeight;
  });
  busy = false;
  updateInsert();
  if (res.ok) {
    result.append(el("p", { class: "ok" }, `Done: ${res.built} features added with ${res.requests} requests.`));
    if (res.volume) {
      const v = res.volume;
      const line =
        v.local_mm3 === null
          ? `Volume in Onshape: ${v.onshape_mm3} mm³ (${v.parts} part${v.parts === 1 ? "" : "s"}).`
          : `Volume in Onshape: ${v.onshape_mm3} mm³, fsgen's local build: ${v.local_mm3} mm³ (${v.matches ? "match" : "differ"}).`;
      result.append(el("p", { class: v.matches === false ? "warn" : "" }, line));
    }
  } else {
    result.append(el("p", { class: "err" }, res.error || "Stopped."));
    if (res.built) result.append(el("p", {}, `${res.built} features were added before it stopped.`));
  }
  if (res.warnings.length) result.append(el("ul", {}, ...res.warnings.map((w) => el("li", { class: "warn" }, w))));
});

// ------------------------------------------------------------------------------------------------ start

takeTokenFromFragment();
loadToken();
showContext();
showAuth();
setInterval(showAuth, 60000);
