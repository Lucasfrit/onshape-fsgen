import { test } from "node:test";
import assert from "node:assert/strict";
import worker, { allowed, makeState, checkState } from "../worker/worker.js";

const env = {
  ONSHAPE_CLIENT_ID: "client-123",
  ONSHAPE_CLIENT_SECRET: "secret-xyz",
  STATE_SECRET: "state-secret-for-tests-0123456789",
  ASSETS: { fetch: async () => new Response("panel", { status: 200 }) },
};
const D = "0123456789abcdef01234567";
const ORIGIN = "https://app.example.dev";

function withFetch(fake, fn) {
  const real = globalThis.fetch;
  globalThis.fetch = fake;
  return fn().finally(() => {
    globalThis.fetch = real;
  });
}

test("only the endpoints the app needs are forwarded", () => {
  assert.ok(allowed("POST", `partstudios/d/${D}/w/${D}/e/${D}/features`));
  assert.ok(allowed("POST", `partstudios/d/${D}/w/${D}/e/${D}/features/featureid/FvL6_x0`));
  assert.ok(allowed("POST", `partstudios/d/${D}/w/${D}/e/${D}/featurescript`));
  assert.ok(allowed("GET", `partstudios/d/${D}/w/${D}/e/${D}/massproperties`));
  assert.ok(allowed("POST", `variables/d/${D}/w/${D}/variablestudio`));
  assert.ok(!allowed("DELETE", `partstudios/d/${D}/w/${D}/e/${D}/features/featureid/F1`));
  assert.ok(!allowed("GET", "documents"));
  assert.ok(!allowed("POST", `partstudios/d/${D}/v/${D}/e/${D}/features`)); // versions are read-only
  assert.ok(!allowed("POST", `partstudios/d/${D}/w/${D}/e/${D}/features/../../../../documents`));
});

test("state is signed, carries the panel context, and expires", async () => {
  const s = await makeState(env.STATE_SECRET, { ret: "documentId=a&elementId=b", mode: "frame", nonce: "" }, 1000);
  assert.deepEqual(await checkState(env.STATE_SECRET, s, 2000), { ret: "documentId=a&elementId=b", mode: "frame", nonce: "" });
  assert.equal(await checkState(env.STATE_SECRET, s, 1000 + 11 * 60 * 1000), null);
  assert.equal(await checkState("other-secret", s, 2000), null);
  const [body, sig] = s.split(".");
  assert.equal(await checkState(env.STATE_SECRET, `${body}x.${sig}`, 2000), null);
  assert.equal(await checkState(env.STATE_SECRET, "garbage", 2000), null);
});

test("/auth/start redirects to Onshape with our callback and a state holding only context keys", async () => {
  const ret = encodeURIComponent(`documentId=${D}&workspaceId=${D}&elementId=${D}&wvm=w&evil=1`);
  const r = await worker.fetch(new Request(`${ORIGIN}/auth/start?mode=frame&return=${ret}`), env);
  assert.equal(r.status, 302);
  const loc = new URL(r.headers.get("location"));
  assert.equal(loc.origin + loc.pathname, "https://oauth.onshape.com/oauth/authorize");
  assert.equal(loc.searchParams.get("client_id"), "client-123");
  assert.equal(loc.searchParams.get("response_type"), "code");
  assert.equal(loc.searchParams.get("redirect_uri"), `${ORIGIN}/auth/callback`);
  const st = await checkState(env.STATE_SECRET, loc.searchParams.get("state"));
  assert.equal(st.ret, `documentId=${D}&workspaceId=${D}&elementId=${D}&wvm=w`);
  assert.ok(!loc.toString().includes("secret-xyz"));
});

test("/auth/callback exchanges the code and returns to the panel with the token in the fragment", async () => {
  const state = await makeState(env.STATE_SECRET, { ret: `documentId=${D}`, mode: "frame", nonce: "" });
  let sent;
  await withFetch(
    async (url, init) => {
      sent = sent || { url: String(url), body: new URLSearchParams(init.body) }; // the code exchange, not the refresh after it
      return Response.json({ access_token: "tok.abc", expires_in: 3600, refresh_token: "never-leaves" });
    },
    async () => {
      const r = await worker.fetch(new Request(`${ORIGIN}/auth/callback?code=c0de&state=${encodeURIComponent(state)}`), env);
      assert.equal(r.status, 302);
      const loc = r.headers.get("location");
      assert.equal(loc, `${ORIGIN}/?documentId=${D}#access_token=tok.abc&expires_in=3600`);
      assert.ok(!loc.includes("never-leaves"));
    },
  );
  assert.equal(sent.url, "https://oauth.onshape.com/oauth/token");
  assert.equal(sent.body.get("grant_type"), "authorization_code");
  assert.equal(sent.body.get("code"), "c0de");
  assert.equal(sent.body.get("client_secret"), "secret-xyz");
});

test("/auth/callback in popup mode posts the token to the opener on our origin only", async () => {
  const state = await makeState(env.STATE_SECRET, { ret: "", mode: "popup", nonce: "n".repeat(20) });
  await withFetch(
    async () => Response.json({ access_token: "tok</script>", expires_in: 3600 }),
    async () => {
      const r = await worker.fetch(new Request(`${ORIGIN}/auth/callback?code=c&state=${encodeURIComponent(state)}`), env);
      const body = await r.text();
      assert.ok(body.includes(`"${ORIGIN}"`));
      assert.ok(!body.includes("</script>\""), "token cannot close the script tag");
      assert.ok(body.includes("fsgen-auth"));
    },
  );
});

test("popup sign-in: the token can be collected once by its nonce, and only with it", async () => {
  const nonce = "p".repeat(24);
  const state = await makeState(env.STATE_SECRET, { ret: "", mode: "popup", nonce });
  await withFetch(
    async () => Response.json({ access_token: "tok.poll", expires_in: 1800 }),
    async () => {
      await worker.fetch(new Request(`${ORIGIN}/auth/callback?code=c&state=${encodeURIComponent(state)}`), env);
    },
  );
  assert.equal((await worker.fetch(new Request(`${ORIGIN}/auth/poll?nonce=${"q".repeat(24)}`), env)).status, 204);
  const r = await worker.fetch(new Request(`${ORIGIN}/auth/poll?nonce=${nonce}`), env);
  assert.equal(r.status, 200);
  assert.deepEqual(await r.json(), { accessToken: "tok.poll", expiresIn: 1800 });
  assert.equal((await worker.fetch(new Request(`${ORIGIN}/auth/poll?nonce=${nonce}`), env)).status, 204);
});

test("/auth/callback explains a rejected client secret", async () => {
  const state = await makeState(env.STATE_SECRET, { ret: "", mode: "frame", nonce: "" });
  await withFetch(
    async () => new Response('{"error":"invalid_client"}', { status: 401 }),
    async () => {
      const r = await worker.fetch(new Request(`${ORIGIN}/auth/callback?code=c&state=${encodeURIComponent(state)}`), env);
      assert.equal(r.status, 502);
      assert.match(await r.text(), /client id or secret \(401\).*"=" signs/s);
    },
  );
});

test("/auth/callback refuses a forged state", async () => {
  const r = await worker.fetch(new Request(`${ORIGIN}/auth/callback?code=c&state=abc.def`), env);
  assert.equal(r.status, 400);
});

test("/api proxy: refuses other endpoints and missing tokens, forwards allowed calls with the bearer token", async () => {
  const p = `partstudios/d/${D}/w/${D}/e/${D}/features`;
  assert.equal((await worker.fetch(new Request(`${ORIGIN}/api/v10/documents`, { headers: { authorization: "Bearer t" } }), env)).status, 403);
  assert.equal((await worker.fetch(new Request(`${ORIGIN}/api/v10/${p}`, { method: "POST", body: "{}" }), env)).status, 401);
  let seen;
  await withFetch(
    async (url, init) => {
      seen = { url: String(url), init };
      return new Response('{"feature":{"featureId":"F1"}}', { status: 200, headers: { "content-type": "application/json", "set-cookie": "x=1" } });
    },
    async () => {
      const r = await worker.fetch(
        new Request(`${ORIGIN}/api/v10/${p}`, { method: "POST", body: '{"feature":{}}', headers: { authorization: "Bearer tok.abc", cookie: "c=1" } }),
        env,
      );
      assert.equal(r.status, 200);
      assert.equal(r.headers.get("set-cookie"), null);
      assert.deepEqual(await r.json(), { feature: { featureId: "F1" } });
    },
  );
  assert.equal(seen.url, `https://cad.onshape.com/api/v10/${p}`);
  assert.equal(seen.init.headers.authorization, "Bearer tok.abc");
  assert.equal(seen.init.headers.cookie, undefined);
  assert.equal(seen.init.body, '{"feature":{}}');
});

test("everything else is the panel", async () => {
  const r = await worker.fetch(new Request(`${ORIGIN}/?documentId=${D}`), env);
  assert.equal(await r.text(), "panel");
});

test("sign-in trades the refresh token for a fresh access token, and keeps the first one if that fails", async () => {
  for (const [refreshOk, want] of [[true, "tok.fresh"], [false, "tok.old"]]) {
    const nonce = (refreshOk ? "r" : "s").repeat(24);
    const state = await makeState(env.STATE_SECRET, { ret: "", mode: "popup", nonce });
    const grants = [];
    await withFetch(
      async (_url, init) => {
        const form = new URLSearchParams(init.body);
        grants.push(form.get("grant_type"));
        if (form.get("grant_type") === "authorization_code") {
          return Response.json({ access_token: "tok.old", refresh_token: "ref.1", expires_in: 2600 });
        }
        assert.equal(form.get("refresh_token"), "ref.1");
        assert.equal(form.get("client_secret"), env.ONSHAPE_CLIENT_SECRET);
        return refreshOk ? Response.json({ access_token: "tok.fresh", expires_in: 3600 }) : new Response("no", { status: 400 });
      },
      async () => {
        await worker.fetch(new Request(`${ORIGIN}/auth/callback?code=c&state=${encodeURIComponent(state)}`), env);
      },
    );
    assert.deepEqual(grants, ["authorization_code", "refresh_token"]);
    const r = await worker.fetch(new Request(`${ORIGIN}/auth/poll?nonce=${nonce}`), env);
    assert.equal((await r.json()).accessToken, want);
  }
});
