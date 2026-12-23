// The panel shown inside Onshape (an Element right panel extension of a Part Studio).
// Onshape opens it with ?documentId=…&workspaceId=…&wvm=w&elementId=… (see README.md for the action URL).
import { insertBundle, StopError, typeLabel, validateBundle } from "./inserter.js";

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

let token = null; // {value, expires, name}
let bundle = null;
let busy = false;
let last = null; // the result of the last run, for Continue
let done = false; // the current file was added, or stopped in a way Continue can't fix; choose it again to restart
const CAN_CONTINUE = new Set(["auth", "rate", "forbidden"]);

function el(tag, attrs = {}, ...children) {
  const e = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (v === false || v === null || v === undefined) continue;
    e.setAttribute(k, v === true ? "" : v);
  }
  for (const c of children) if (c !== null && c !== undefined && c !== false) e.append(c);
  return e;
}

const plural = (n, one, many = `${one}s`) => `${n} ${n === 1 ? one : many}`;
const mm3 = (v) => `${Number(v).toLocaleString("en-US", { maximumFractionDigits: 3 })} mm³`;

// ------------------------------------------------------------------------------------------------ context

function showContext() {
  const box = $("context");
  if (contextOk) {
    box.hidden = true;
    return;
  }
  box.hidden = false;
  box.className = "notice err";
  if (ctx.did && ctx.wvm !== "w") {
    box.textContent = "This is a saved version, which can't be changed. Switch to the main workspace (or another branch) and open the panel again.";
  } else {
    box.textContent = "Open this panel from the right side panel of a Part Studio.";
  }
}

// ------------------------------------------------------------------------------------------------ sign-in

function takeTokenFromFragment() {
  if (!location.hash.includes("access_token=")) return;
  const h = new URLSearchParams(location.hash.slice(1));
  history.replaceState(null, "", location.pathname + location.search); // drop the token from the address
  setToken(h.get("access_token"), Number(h.get("expires_in")) || 3600);
}

function saveToken() {
  try {
    if (token) sessionStorage.setItem("fsgen-token", JSON.stringify(token));
    else sessionStorage.removeItem("fsgen-token");
  } catch {
    /* storage blocked in this frame: keep it in memory only */
  }
}

function setToken(value, expiresIn) {
  if (!value) return;
  token = { value, expires: Date.now() + (expiresIn - 60) * 1000, name: null };
  saveToken();
  showAuth();
  checkSignIn();
}

function loadToken() {
  try {
    const t = JSON.parse(sessionStorage.getItem("fsgen-token") || "null");
    if (t && t.value && t.expires > Date.now()) token = t;
  } catch {
    /* ignore */
  }
}

function dropToken() {
  token = null;
  saveToken();
  showAuth();
}

const signedIn = () => !!(token && token.expires > Date.now());

// One request that confirms the sign-in still works (access can be removed in Onshape at any time) and gets the
// name to show.
async function checkSignIn() {
  if (!signedIn()) return;
  try {
    const info = await api.get("users/sessioninfo");
    if (token) {
      token.name = (info && info.name) || null;
      saveToken();
    }
    showAuth();
  } catch (e) {
    if (e instanceof StopError && e.kind === "auth") {
      $("auth-status").replaceChildren(el("span", { class: "err" }, e.message));
    }
  }
}

function showAuth() {
  const s = $("auth-status");
  if (signedIn()) {
    s.className = "";
    s.replaceChildren(el("span", { class: "dot ok", "aria-hidden": "true" }), token.name ? `Signed in as ${token.name}` : "Signed in");
    $("signin").textContent = "Sign in again";
    $("signin").classList.add("quiet");
  } else {
    if (!s.querySelector(".err")) {
      s.className = "muted";
      s.textContent = "Not signed in.";
    }
    $("signin").textContent = "Sign in with Onshape";
    $("signin").classList.remove("quiet");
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
      if (r.status !== 200) return; // 204: not signed in yet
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

// ------------------------------------------------------------------------------------------------ the part file

function resetRun() {
  last = null;
  done = false;
  $("features").replaceChildren();
  $("result").replaceChildren();
  $("progress").hidden = true;
}

function showBundle(text, source) {
  const summary = $("summary");
  const messages = $("messages");
  summary.replaceChildren();
  summary.hidden = true;
  messages.replaceChildren();
  bundle = null;
  resetRun();
  let parsed;
  try {
    parsed = JSON.parse(text);
  } catch {
    messages.append(el("li", { class: "err" }, `${source} isn't a part file from fsgen (it isn't JSON text).`));
    updateInsert();
    return;
  }
  const v = validateBundle(parsed);
  if (v.errors.length) {
    messages.append(
      el("li", { class: "err" }, `${source} can't be used. Make it again with fsgen; if that doesn't help, send this to support:`),
      el("li", { class: "detail" }, el("details", {}, el("summary", {}, "What's wrong"), el("ul", {}, ...v.errors.map((e) => el("li", {}, e))))),
    );
    updateInsert();
    return;
  }
  const s = v.summary;
  const chips = [
    plural(s.features, "feature"),
    plural(s.sketches, "sketch", "sketches"),
    s.variables ? plural(s.variables, "variable") : null,
  ].filter(Boolean);
  summary.append(
    el("div", { class: "part-name" }, s.name || "Unnamed part"),
    el("div", { class: "chips" }, ...chips.map((c) => el("span", { class: "chip" }, c))),
    s.variables
      ? el("p", { class: "muted small" }, `The variables go into a new Variable Studio, "${parsed.variableStudio.name}", so you can change the sizes later.`)
      : null,
    el(
      "details",
      { class: "small" },
      el("summary", {}, "File details"),
      el(
        "table",
        {},
        ...[
          ["Made with", s.generator || "unknown"],
          ["FeatureScript", s.featureScriptVersion || "not given"],
          ["Volume in the file", s.localVolume === null ? "not given" : mm3(s.localVolume)],
          ["Sketches on part faces", String(s.faceSketches)],
        ].map(([k, val]) => el("tr", {}, el("td", {}, k), el("td", {}, val))),
      ),
    ),
  );
  summary.hidden = false;
  for (const w of v.warnings) messages.append(el("li", { class: "warn" }, w));
  bundle = parsed;
  showFeatureList();
  updateInsert();
}

async function readFile(file) {
  if (!file) return;
  if (file.size > 20 * 1024 * 1024) {
    resetRun();
    $("messages").replaceChildren(el("li", { class: "err" }, "This file is larger than 20 MB, so it isn't a part file from fsgen."));
    return;
  }
  showBundle(await file.text(), `"${file.name}"`);
}

$("file").addEventListener("change", (ev) => {
  readFile(ev.target.files[0]);
  ev.target.value = ""; // choosing the same file again reads it again
});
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

// ------------------------------------------------------------------------------------------------ adding

function updateInsert() {
  const b = $("insert");
  const hint = $("insert-hint");
  const left = bundle ? bundle.features.filter((f) => !(last && last.ids && f.name in last.ids)).length : 0;
  b.disabled = busy || done || !bundle || !signedIn() || !contextOk;
  if (busy) b.textContent = "Adding…";
  else if (done) b.textContent = last && !last.ok ? "Stopped" : "Added";
  else if (last && !last.ok && left) b.textContent = `Continue (${plural(left, "feature")} left)`;
  else b.textContent = bundle ? `Add ${plural(bundle.features.length, "feature")}` : "Add features";
  if (!contextOk) hint.textContent = "";
  else if (!signedIn()) hint.textContent = "Sign in first.";
  else if (!bundle) hint.textContent = "Choose a part file first.";
  else if (done && last && !last.ok) hint.textContent = "Fix the problem, then choose the file again to start over.";
  else if (done) hint.textContent = "Choose a file again to add another copy.";
  else hint.textContent = "They are added at the end of the feature list, one by one.";
}

const ICON = { pending: "", running: "", OK: "✓", WARNING: "!", INFO: "✓", ERROR: "✕" };

function showFeatureList() {
  $("features").replaceChildren(
    ...bundle.features.map((f, i) =>
      el(
        "li",
        { "data-i": String(i), class: "pending" },
        el("span", { class: "state", "aria-hidden": "true" }),
        el("span", { class: "fname" }, f.name),
        el("span", { class: "ftype" }, typeLabel(f.type)),
      ),
    ),
  );
}

function markFeature(i, cls, note) {
  const li = $("features").querySelector(`li[data-i="${i}"]`);
  if (!li) return;
  li.className = cls;
  li.querySelector(".state").textContent = ICON[cls] || "";
  li.querySelector(".note")?.remove();
  if (note) li.append(el("span", { class: "note" }, note));
  if (cls === "running") li.scrollIntoView({ block: "nearest" });
}

function progress(doneCount, total, text) {
  $("progress").hidden = false;
  $("bar-fill").style.width = `${total ? Math.round((100 * doneCount) / total) : 0}%`;
  $("progress-text").textContent = text;
}

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

const api = {
  async request(method, path, body, query) {
    for (let attempt = 0; ; attempt++) {
      if (!signedIn()) throw new StopError("auth", "Your sign-in has ended. Sign in again, then press Continue.");
      const qs = query ? `?${new URLSearchParams(query)}` : "";
      let r;
      try {
        r = await fetch(`/api/v10/${path}${qs}`, {
          method,
          headers: { authorization: `Bearer ${token.value}`, ...(body !== undefined ? { "content-type": "application/json" } : {}) },
          body: body !== undefined ? JSON.stringify(body) : undefined,
        });
      } catch {
        throw new StopError("network", "The connection was lost. Check the feature list to see what was added, then try again.");
      }
      if (r.status === 429) {
        const wait = Number(r.headers.get("retry-after")) || 2 ** attempt;
        if (wait > 30 || attempt >= 5) {
          throw new StopError("rate",
            `Onshape asked this app to slow down. Wait about ${plural(Math.max(1, Math.ceil(wait / 60)), "minute")}, then press Continue.`);
        }
        $("progress-text").textContent = `Onshape asked to slow down. Waiting ${plural(Math.ceil(wait), "second")}…`;
        await sleep(wait * 1000);
        continue;
      }
      if (r.status === 401) {
        dropToken();
        throw new StopError("auth", "Your sign-in has ended, or the app's access was removed in Onshape. Sign in again, then press Continue.");
      }
      if (r.status === 403) {
        throw new StopError("forbidden", "Onshape didn't allow this change. You need edit rights in this document.");
      }
      const text = await r.text();
      if (!r.ok) {
        const e = new Error(r.status >= 500
          ? `Onshape had a problem (${r.status}). Look at the feature list to see what was added, then try again later.`
          : `Onshape refused a request (${r.status}).`);
        e.detail = `${method} ${path} → ${r.status}: ${text.slice(0, 400)}`;
        throw e;
      }
      try {
        return text ? JSON.parse(text) : null;
      } catch {
        throw new Error("Onshape sent an answer this app couldn't read.");
      }
    }
  },
  post(path, body, query) {
    return this.request("POST", path, body, query);
  },
  get(path, query) {
    return this.request("GET", path, undefined, query);
  },
};

function showResult(res) {
  const result = $("result");
  result.replaceChildren();
  const total = bundle.features.length;
  const added = Object.keys(res.ids).length;
  if (res.ok) {
    const vs = bundle.variableStudio && bundle.variableStudio.variables.length ? bundle.variableStudio : null;
    result.append(
      el("p", { class: "outcome ok" }, `Done. ${plural(added, "feature")} added${vs ? `, with the variables in "${vs.name}"` : ""}.`),
    );
    const v = res.volume;
    if (v && v.matches === true) result.append(el("p", { class: "check ok" }, `✓ The shape matches the file (${mm3(v.added_mm3)}).`));
    else if (v && v.hadParts) result.append(el("p", { class: "check muted" }, "The Part Studio already had parts, so the shape wasn't compared with the file."));
    else if (v && v.matches === false) {
      result.append(el("p", { class: "check warn" }, `The volume in Onshape (${mm3(v.added_mm3)}) differs from the file (${mm3(v.local_mm3)}). Look the part over.`));
    }
  } else {
    const box = el("div", { class: "problem" }, el("p", { class: "outcome err" }, res.error || "Stopped."));
    if (res.stop === "feature") {
      box.append(el("p", {}, `${added - 1} of ${total} features were added. The one that failed stays in the feature ` +
        "list so you can look at it; the ones after it were not added."));
    } else if (CAN_CONTINUE.has(res.stop)) {
      box.append(el("p", {}, `${added} of ${total} features were added so far. Continue adds the rest.`));
    } else if (added) {
      box.append(el("p", {}, `${plural(added, "feature")} of ${total} were added and stay in the feature list.`));
    }
    result.append(box);
  }
  const warnings = res.warnings.filter((w) => !/differs from the file/.test(w));
  if (warnings.length) {
    result.append(el("p", { class: "small" }, "Good to know:"), el("ul", { class: "messages" }, ...warnings.map((w) => el("li", { class: "warn" }, w))));
  }
  result.append(
    el(
      "details",
      { class: "small" },
      el("summary", {}, "Technical details"),
      el("p", { class: "muted" }, `${plural(res.requests, "request")} to Onshape in this run.`),
      res.detail ? el("pre", {}, res.detail) : null,
    ),
  );
}

$("insert").addEventListener("click", async () => {
  if (!bundle || busy || done) return;
  busy = true;
  const resume = last && !last.ok ? last : null;
  updateInsert();
  $("result").replaceChildren();
  const total = bundle.features.length;
  let count = resume ? Object.keys(resume.ids).length : 0;
  progress(count, total, "Starting…");
  let detail = null;
  const wrapped = {
    async post(p, b, q) {
      try {
        return await api.post(p, b, q);
      } catch (e) {
        detail = e.detail || detail;
        throw e;
      }
    },
    async get(p, q) {
      try {
        return await api.get(p, q);
      } catch (e) {
        detail = e.detail || detail;
        throw e;
      }
    },
  };
  const res = await insertBundle(bundle, wrapped, ctx, (e) => {
    if (e.kind === "variables") progress(count, total, `Variable Studio "${e.name}" added.`);
    if (e.kind === "start") {
      markFeature(e.index, "running");
      progress(count, total, `Adding ${e.name} (${e.index + 1} of ${total})…`);
    }
    if (e.kind === "feature") {
      if (e.status !== "ERROR") count++;
      markFeature(e.index, e.status === "OK" && !e.note ? "OK" : e.status === "ERROR" ? "ERROR" : "WARNING", e.note);
      progress(count, total, `${count} of ${total} added.`);
    }
  }, { resume });
  res.detail = detail;
  // the feature that was running when a stop came was not added
  for (const li of $("features").querySelectorAll("li.running")) markFeature(li.dataset.i, "pending");
  busy = false;
  last = res;
  done = res.ok || !CAN_CONTINUE.has(res.stop);
  progress(count, total, res.ok ? `${count} of ${total} added.` : `Stopped after ${count} of ${total}.`);
  showResult(res);
  updateInsert();
});

// ------------------------------------------------------------------------------------------------ start

takeTokenFromFragment();
loadToken();
showContext();
showAuth();
checkSignIn();
setInterval(showAuth, 60000);
