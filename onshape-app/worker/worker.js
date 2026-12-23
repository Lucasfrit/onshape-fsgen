// Cloudflare Worker for the fsgen Onshape app.
//
//   /                 the panel (static files from ../public, served by the assets binding)
//   /auth/start       starts Onshape's OAuth sign-in (opened in a popup by the panel)
//   /auth/callback    Onshape redirects here; exchanges the code for an access token and hands it to the panel
//   /auth/poll        popup sign-in: the panel collects its token here if the popup could not message it
//   /api/v10/...      forwards the panel's calls to Onshape's REST API (only the endpoints the app needs)
//
// The worker keeps no tokens and no user data: the access token lives in the panel's memory and expires after an
// hour. The OAuth client secret is a worker secret (wrangler secret put ONSHAPE_CLIENT_SECRET).
//
// Environment: ONSHAPE_CLIENT_ID, ONSHAPE_CLIENT_SECRET, STATE_SECRET (any long random string),
// ONSHAPE_OAUTH (default https://oauth.onshape.com), ONSHAPE_API (default https://cad.onshape.com).

const API_VERSION = "v10";

// What the panel may call: method + path pattern under /api/v10/. Everything else is refused.
const ALLOWED = [
  ["POST", /^partstudios\/d\/[0-9a-f]{24}\/w\/[0-9a-f]{24}\/e\/[0-9a-f]{24}\/features$/],
  ["POST", /^partstudios\/d\/[0-9a-f]{24}\/w\/[0-9a-f]{24}\/e\/[0-9a-f]{24}\/features\/featureid\/[A-Za-z0-9_]+$/],
  ["POST", /^partstudios\/d\/[0-9a-f]{24}\/w\/[0-9a-f]{24}\/e\/[0-9a-f]{24}\/featurescript$/],
  ["GET", /^partstudios\/d\/[0-9a-f]{24}\/w\/[0-9a-f]{24}\/e\/[0-9a-f]{24}\/massproperties$/],
  ["POST", /^variables\/d\/[0-9a-f]{24}\/w\/[0-9a-f]{24}\/variablestudio$/],
  ["POST", /^variables\/d\/[0-9a-f]{24}\/w\/[0-9a-f]{24}\/e\/[0-9a-f]{24}\/variables$/],
  ["POST", /^variables\/d\/[0-9a-f]{24}\/w\/[0-9a-f]{24}\/e\/[0-9a-f]{24}\/variablestudioreferences$/],
];

export function allowed(method, path) {
  return ALLOWED.some(([m, re]) => m === method && re.test(path));
}

// ------------------------------------------------------------------------------------------------ signed state

const enc = new TextEncoder();
const b64url = (bytes) => btoa(String.fromCharCode(...bytes)).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
const unb64url = (s) => new TextDecoder().decode(Uint8Array.from(atob(s.replace(/-/g, "+").replace(/_/g, "/")), (c) => c.charCodeAt(0)));

async function hmac(secret, text) {
  const key = await crypto.subtle.importKey("raw", enc.encode(secret), { name: "HMAC", hash: "SHA-256" }, false, [
    "sign",
  ]);
  return b64url(new Uint8Array(await crypto.subtle.sign("HMAC", key, enc.encode(text))));
}

/**
 * OAuth state = payload.signature, payload = base64url JSON {r: the panel's query string, m: "frame" | "popup",
 * n: nonce, e: expiry}. Proves the callback answers a sign-in this worker started, and carries the panel's
 * Onshape context (document, workspace, element) through the round trip without any storage.
 */
export async function makeState(secret, { ret, mode, nonce }, now = Date.now()) {
  const body = b64url(enc.encode(JSON.stringify({ r: ret, m: mode, n: nonce, e: now + 10 * 60 * 1000 })));
  return `${body}.${await hmac(secret, body)}`;
}

export async function checkState(secret, state, now = Date.now()) {
  const parts = String(state || "").split(".");
  if (parts.length !== 2) return null;
  const [body, sig] = parts;
  if ((await hmac(secret, body)) !== sig) return null;
  let p;
  try {
    p = JSON.parse(unb64url(body));
  } catch {
    return null;
  }
  if (!p || !(Number(p.e) > now)) return null;
  return { ret: String(p.r || ""), mode: p.m === "popup" ? "popup" : "frame", nonce: String(p.n || "") };
}

// ------------------------------------------------------------------------------------------------ handlers

const html = (body, status = 200) =>
  new Response(body, {
    status,
    headers: {
      "content-type": "text/html; charset=utf-8",
      "cache-control": "no-store",
      "content-security-policy": "default-src 'none'; script-src 'unsafe-inline'",
    },
  });

function esc(s) {
  return String(s).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);
}

// The panel's query string as Onshape sent it: only the context parameters, nothing else.
const CONTEXT_KEYS = ["documentId", "workspaceId", "elementId", "wvm", "server", "companyId", "userId", "locale"];
function cleanReturn(q) {
  const inp = new URLSearchParams(q || "");
  const out = new URLSearchParams();
  for (const k of CONTEXT_KEYS) if (inp.get(k)) out.set(k, inp.get(k).slice(0, 200));
  return out.toString();
}

// Tokens from popup sign-ins, kept for 2 minutes and handed out once to whoever presents the (random, 24-byte)
// nonce the panel generated. Memory only: this covers a local `wrangler dev` (one process), where the in-frame
// sign-in is blocked by the browser's local-network protection; deployed, the in-frame sign-in is the normal route.
const parked = new Map();
function parkToken(nonce, accessToken, expiresIn) {
  const now = Date.now();
  for (const [k, v] of parked) if (v.until < now) parked.delete(k);
  if (nonce) parked.set(nonce, { accessToken, expiresIn, until: now + 2 * 60 * 1000 });
}

function authPoll(request) {
  const nonce = new URL(request.url).searchParams.get("nonce") || "";
  const hit = parked.get(nonce);
  const headers = { "content-type": "application/json", "cache-control": "no-store" };
  if (!/^[A-Za-z0-9_-]{16,64}$/.test(nonce) || !hit || hit.until < Date.now()) {
    // 204, not 404: polling must not fill the browser console with errors (an App Store review point)
    return new Response(null, { status: 204, headers: { "cache-control": "no-store" } });
  }
  parked.delete(nonce);
  return new Response(JSON.stringify({ accessToken: hit.accessToken, expiresIn: hit.expiresIn }), { headers });
}

async function authStart(request, env) {
  const url = new URL(request.url);
  const mode = url.searchParams.get("mode") === "popup" ? "popup" : "frame";
  const nonce = url.searchParams.get("nonce") || "";
  if (mode === "popup" && !/^[A-Za-z0-9_-]{16,64}$/.test(nonce)) return html("Bad sign-in request.", 400);
  const auth = new URL("/oauth/authorize", env.ONSHAPE_OAUTH || "https://oauth.onshape.com");
  auth.searchParams.set("response_type", "code");
  auth.searchParams.set("client_id", env.ONSHAPE_CLIENT_ID);
  auth.searchParams.set("redirect_uri", `${url.origin}/auth/callback`);
  auth.searchParams.set("state", await makeState(env.STATE_SECRET, { ret: cleanReturn(url.searchParams.get("return")), mode, nonce }));
  return Response.redirect(auth.toString(), 302);
}

// When the app already has access, Onshape's token endpoint can hand back the access token it issued earlier,
// and the API can reject that one ("invalid_token") while sign-in keeps returning it, even after the user
// removes and grants the app's access again (seen on 2026-12-23). Trading the refresh token for a new access
// token right away avoids that; if the trade fails, the first token is kept.
async function freshToken(tok, env) {
  if (!tok || !tok.refresh_token) return tok;
  try {
    const r = await fetch(new URL("/oauth/token", env.ONSHAPE_OAUTH || "https://oauth.onshape.com"), {
      method: "POST",
      headers: { "content-type": "application/x-www-form-urlencoded" },
      body: new URLSearchParams({
        grant_type: "refresh_token",
        refresh_token: tok.refresh_token,
        client_id: String(env.ONSHAPE_CLIENT_ID || "").trim(),
        client_secret: String(env.ONSHAPE_CLIENT_SECRET || "").trim(),
      }),
    });
    if (!r.ok) return tok;
    const fresh = await r.json();
    return fresh && fresh.access_token ? fresh : tok;
  } catch {
    return tok;
  }
}

async function authCallback(request, env) {
  const url = new URL(request.url);
  const st = await checkState(env.STATE_SECRET, url.searchParams.get("state"));
  const code = url.searchParams.get("code");
  if (!st || !code) return html("Sign-in failed or expired. Close this and try again.", 400);
  const r = await fetch(new URL("/oauth/token", env.ONSHAPE_OAUTH || "https://oauth.onshape.com"), {
    method: "POST",
    headers: { "content-type": "application/x-www-form-urlencoded" },
    body: new URLSearchParams({
      grant_type: "authorization_code",
      code,
      client_id: String(env.ONSHAPE_CLIENT_ID || "").trim(),
      client_secret: String(env.ONSHAPE_CLIENT_SECRET || "").trim(),
      redirect_uri: `${url.origin}/auth/callback`,
    }),
  });
  if (r.status === 400 || r.status === 401) {
    return html(
      `Onshape did not accept this app's client id or secret (${r.status}). Check ONSHAPE_CLIENT_ID and ` +
        "ONSHAPE_CLIENT_SECRET (in .dev.vars, or the worker's secrets): the secret often ends in one or more " +
        "\"=\" signs, which are easy to lose when copying. Restart the worker after fixing it.",
      502,
    );
  }
  if (!r.ok) return html(`Onshape refused the sign-in (${r.status}). Close this and try again.`, 502);
  const tok = await freshToken(await r.json(), env);
  if (st.mode === "popup") {
    // Hand the token to the panel that opened this window (same origin only). If the browser cut the link to the
    // opener (Onshape's sign-in page can isolate the window), park it for the panel to collect by its nonce.
    parkToken(st.nonce, tok.access_token, tok.expires_in);
    const msg = JSON.stringify({ type: "fsgen-auth", nonce: st.nonce, accessToken: tok.access_token, expiresIn: tok.expires_in });
    return html(
      `<!doctype html><meta charset="utf-8"><title>Signed in</title><p>Signed in. You can close this window.</p>` +
        `<script>try{window.opener&&window.opener.postMessage(${msg.replace(/</g, "\\u003c")},${JSON.stringify(url.origin)});}` +
        `catch(e){}setTimeout(function(){window.close();},300);</script>`,
    );
  }
  // in the panel's own frame: back to the panel with the token in the fragment (never sent to a server)
  const frag = new URLSearchParams({ access_token: tok.access_token, expires_in: String(tok.expires_in || 3600) });
  return new Response(null, {
    status: 302,
    headers: { location: `${url.origin}/?${st.ret}#${frag}`, "cache-control": "no-store", "referrer-policy": "no-referrer" },
  });
}

async function apiProxy(request, env) {
  const url = new URL(request.url);
  const path = url.pathname.slice(`/api/${API_VERSION}/`.length);
  if (!allowed(request.method, path)) return new Response("Not an endpoint this app uses.", { status: 403 });
  const auth = request.headers.get("authorization") || "";
  if (!/^Bearer [A-Za-z0-9._~+/=-]+$/.test(auth)) return new Response("Sign in first.", { status: 401 });
  const target = new URL(`/api/${API_VERSION}/${path}${url.search}`, env.ONSHAPE_API || "https://cad.onshape.com");
  const r = await fetch(target, {
    method: request.method,
    headers: {
      authorization: auth,
      accept: "application/json;charset=UTF-8; qs=0.09",
      ...(request.method === "POST" ? { "content-type": "application/json" } : {}),
    },
    body: request.method === "POST" ? await request.text() : undefined,
    redirect: "manual",
  });
  // pass status, body and the rate-limit hints through; never cookies
  const headers = new Headers({ "content-type": r.headers.get("content-type") || "application/json" });
  for (const h of ["retry-after", "x-rate-limit-remaining"]) if (r.headers.get(h)) headers.set(h, r.headers.get(h));
  return new Response(r.body, { status: r.status, headers });
}

export default {
  async fetch(request, env) {
    const { pathname } = new URL(request.url);
    try {
      if (pathname === "/auth/start") return await authStart(request, env);
      if (pathname === "/auth/callback") return await authCallback(request, env);
      if (pathname === "/auth/poll") return authPoll(request);
      if (pathname.startsWith(`/api/${API_VERSION}/`)) return await apiProxy(request, env);
      return env.ASSETS.fetch(request);
    } catch (e) {
      return new Response(`Internal error: ${esc(e && e.message)}`, { status: 500 });
    }
  },
};
