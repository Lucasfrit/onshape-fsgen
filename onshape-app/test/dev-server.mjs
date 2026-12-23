// Runs the real worker locally against a fake Onshape (OAuth + REST), for trying the panel without an account:
//   node test/dev-server.mjs   ->  http://localhost:8787/?documentId=…&workspaceId=…&wvm=w&elementId=…
// The fake Onshape (port 8788) signs anyone in and keeps the tree in memory (test/fake-onshape.mjs).
import http from "node:http";
import { readFile } from "node:fs/promises";
import { extname, join, normalize } from "node:path";
import { fileURLToPath } from "node:url";
import worker from "../worker/worker.js";
import { FakeOnshape } from "./fake-onshape.mjs";

const APP_PORT = Number(process.env.APP_PORT || 8787);
const FAKE_PORT = Number(process.env.FAKE_PORT || 8788);
const PUBLIC = fileURLToPath(new URL("../public/", import.meta.url));
const TYPES = {
  ".html": "text/html; charset=utf-8", ".js": "text/javascript", ".css": "text/css", ".json": "application/json",
  ".svg": "image/svg+xml",
};

export const fake = new FakeOnshape({
  volume_mm3: Number(process.env.FAKE_VOLUME || 23244.3849),
  faceX: { "qCapEntity(makeId(": [1, 0, 0], "vector(0.0, 0.0, 1.0)": [0, 1, 0], "vector(0.0, 1.0, 0.0)": [-1, 0, 0] },
});

const env = {
  ONSHAPE_CLIENT_ID: "dev-client",
  ONSHAPE_CLIENT_SECRET: "dev-secret",
  STATE_SECRET: "dev-state-secret-0123456789abcdef",
  ONSHAPE_OAUTH: `http://localhost:${FAKE_PORT}`,
  ONSHAPE_API: `http://localhost:${FAKE_PORT}`,
  ASSETS: {
    async fetch(request) {
      let p = new URL(request.url).pathname;
      if (p === "/") p = "/index.html";
      const file = normalize(join(PUBLIC, p));
      if (!file.startsWith(PUBLIC)) return new Response("no", { status: 404 });
      try {
        return new Response(await readFile(file), { headers: { "content-type": TYPES[extname(file)] || "application/octet-stream" } });
      } catch {
        return new Response("not found", { status: 404 });
      }
    },
  },
};

async function toRequest(req, port) {
  const chunks = [];
  for await (const c of req) chunks.push(c);
  const body = chunks.length ? Buffer.concat(chunks) : undefined;
  return new Request(`http://localhost:${port}${req.url}`, { method: req.method, headers: req.headers, body: req.method === "GET" ? undefined : body });
}

async function send(res, r) {
  const headers = {};
  r.headers.forEach((v, k) => (headers[k] = v));
  res.writeHead(r.status, headers);
  res.end(Buffer.from(await r.arrayBuffer()));
}

let revokeAfter = 0;
let featurePosts = 0;
let revoked = false;

const app = http.createServer(async (req, res) => send(res, await worker.fetch(await toRequest(req, APP_PORT), env)));

const fakeServer = http.createServer(async (req, res) => {
  const url = new URL(req.url, `http://localhost:${FAKE_PORT}`);
  if (url.pathname === "/oauth/authorize") {
    const back = new URL(url.searchParams.get("redirect_uri"));
    back.searchParams.set("code", "dev-code");
    back.searchParams.set("state", url.searchParams.get("state"));
    res.writeHead(302, { location: back.toString() });
    return res.end();
  }
  if (url.pathname === "/oauth/token") {
    revoked = false; // signing in again grants access again
    revokeAfter = 0;
    featurePosts = 0;
    res.writeHead(200, { "content-type": "application/json" });
    return res.end(JSON.stringify({ access_token: "dev-token", expires_in: 3600, refresh_token: "r" }));
  }
  if (url.pathname.startsWith("/api/v10/")) {
    if (/\/features$/.test(url.pathname) && revokeAfter && ++featurePosts > revokeAfter) revoked = true;
    if (req.headers.authorization !== "Bearer dev-token" || revoked) {
      res.writeHead(401);
      return res.end("unauthorized");
    }
    const path = url.pathname.slice("/api/v10/".length);
    const chunks = [];
    for await (const c of req) chunks.push(c);
    try {
      const out =
        req.method === "POST"
          ? await fake.post(path, JSON.parse(Buffer.concat(chunks).toString() || "null"), Object.fromEntries(url.searchParams))
          : await fake.get(path, Object.fromEntries(url.searchParams));
      res.writeHead(200, { "content-type": "application/json" });
      return res.end(out === null ? "" : JSON.stringify(out));
    } catch (e) {
      const status = Number(String(e.message).slice(0, 3)) || 400;
      res.writeHead(status, { "content-type": "text/plain" });
      return res.end(e.message);
    }
  }
  if (url.pathname === "/_fake/reset") {
    // a fresh, empty Part Studio: ?volume=<mm³ after the insert>&fail=<feature name>&error=<its message>
    const v = url.searchParams.get("volume");
    revokeAfter = Number(url.searchParams.get("revokeAfter")) || 0; // the user removes the app's access mid-run
    featurePosts = 0;
    revoked = false;
    fake.features = [];
    fake.variableStudios = [];
    fake.requests = [];
    if (v) fake.volume_mm3 = Number(v);
    fake.statuses = url.searchParams.get("fail") ? { [url.searchParams.get("fail")]: "ERROR" } : {};
    fake.errors = url.searchParams.get("fail") ? { [url.searchParams.get("fail")]: url.searchParams.get("error") || "" } : {};
    res.writeHead(204);
    return res.end();
  }
  if (url.pathname === "/_fake/state") {
    res.writeHead(200, { "content-type": "application/json" });
    return res.end(JSON.stringify({ features: fake.features.map((f) => ({ name: f.name, featureId: f.featureId })), variableStudios: fake.variableStudios, requests: fake.requests.length }));
  }
  res.writeHead(404);
  res.end();
});

app.listen(APP_PORT, () => console.log(`panel:        http://localhost:${APP_PORT}/?documentId=${"d".repeat(24)}&workspaceId=${"e".repeat(24)}&wvm=w&elementId=${"f".repeat(24)}`));
fakeServer.listen(FAKE_PORT, () => console.log(`fake Onshape: http://localhost:${FAKE_PORT}`));
