import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { insertBundle, StopError, validateBundle, substitute, quarterTurn, faceTheta, rotateOdd, simplify } from "../public/inserter.js";
import { FakeOnshape } from "./fake-onshape.mjs";

const load = (n) => JSON.parse(readFileSync(new URL(`./bundles/${n}.json`, import.meta.url), "utf8"));
const ctx = { did: "d".repeat(24), wid: "e".repeat(24), eid: "f".repeat(24) };
const NAMES = ["plate", "face_sketches", "constrained_bracket"];

for (const n of NAMES) {
  test(`golden bundle ${n} is valid`, () => {
    const v = validateBundle(load(n));
    assert.deepEqual(v.errors, []);
    assert.equal(v.summary.features, load(n).features.length);
  });
}

test("plate: Variable Studio, then every feature in order with tokens replaced", async () => {
  const b = load("plate");
  const o = new FakeOnshape({ volume_mm3: b.local.volume_mm3 });
  const events = [];
  const res = await insertBundle(b, o, ctx, (e) => events.push(e));
  assert.equal(res.error, null);
  assert.ok(res.ok);
  assert.equal(res.built, b.features.length);
  assert.deepEqual(o.features.map((f) => f.name), b.features.map((f) => f.name));
  const vs = o.variableStudios[0];
  assert.equal(vs.name, b.variableStudio.name);
  assert.deepEqual(vs.variables, b.variableStudio.variables);
  assert.ok(vs.referenced);
  // the posted bodies are the bundle's, with each token replaced by the id returned for that feature
  const ids = Object.fromEntries(o.features.map((f) => [f.name, f.featureId]));
  for (const [i, f] of b.features.entries()) assert.deepEqual(o.features[i].body, substitute(f.feature, ids));
  assert.ok(!JSON.stringify(o.features).includes("{{fid:"));
  assert.equal(res.volume.matches, true);
  // 3 variable-studio calls + 1 per feature + 1 mass-properties check
  assert.equal(res.requests, 1 + 3 + b.features.length + 1);
  assert.equal(events.filter((e) => e.kind === "variables").length, 1);
  assert.deepEqual(events.filter((e) => e.kind === "feature").map((e) => [e.index, e.status]), b.features.map((_, i) => [i, "OK"]));
});

test("face sketches: measures each face and sends the matching quarter-turn variant", async () => {
  const b = load("face_sketches");
  // Onshape's x on each face, per face query: top face as fsgen's (0), block top a quarter turn, side face a half turn
  const o = new FakeOnshape({
    volume_mm3: b.local.volume_mm3,
    faceX: { "qCapEntity(makeId(": [1, 0, 0], "vector(0.0, 0.0, 1.0)": [0, 1, 0], "vector(0.0, 1.0, 0.0)": [-1, 0, 0] },
  });
  const res = await insertBundle(b, o, ctx);
  assert.equal(res.error, null);
  const ids = Object.fromEntries(o.features.map((f) => [f.name, f.featureId]));
  const sent = Object.fromEntries(o.features.map((f) => [f.name, f.body]));
  const face = (n) => b.features.find((f) => f.name === n).face;
  assert.deepEqual(sent["Top face sketch"], substitute(face("Top face sketch").variants["0"], ids));
  assert.deepEqual(sent["Block top sketch"], substitute(face("Block top sketch").variants["90"], ids));
  assert.deepEqual(sent["Block side sketch"], substitute(face("Block side sketch").variants["180"], ids));
  const evals = o.requests.filter((r) => r.path.endsWith("/featurescript"));
  assert.equal(evals.length, 3);
  assert.ok(evals.every((r) => !r.body.script.includes("{{fid:")));
});

test("a sketch that does not solve is re-sent without dimensions, in place", async () => {
  const b = load("constrained_bracket");
  const o = new FakeOnshape({ statuses: { Profile: "WARNING" } });
  const res = await insertBundle(b, o, ctx);
  assert.ok(res.ok, res.error);
  const upd = o.requests.filter((r) => /\/features\/featureid\//.test(r.path));
  assert.equal(upd.length, 1);
  const { featureId, ...rest } = upd[0].body.feature;
  assert.equal(featureId, o.features[0].featureId);
  assert.deepEqual(rest, b.features[0].withoutDims);
  assert.match(res.warnings.join("\n"), /kept without them/);
});

test("stops at the first failing feature and says why and where", async () => {
  const b = load("plate");
  const o = new FakeOnshape({ statuses: { Hole: "ERROR" }, errors: { Hole: "EXTRUDE_NO_DIRECTION" } });
  const res = await insertBundle(b, o, ctx);
  assert.equal(res.ok, false);
  const hole = b.features.find((f) => f.name === "Hole");
  assert.match(res.error, /Extrude "Hole" failed in Onshape: EXTRUDE_NO_DIRECTION \(line \d+ of plate.fs\)/);
  assert.ok(res.error.includes(`line ${hole.line}`));
  assert.equal(res.stop, "feature");
  assert.equal(o.features.at(-1).name, "Hole");
  assert.equal(res.built, b.features.indexOf(hole));
});

test("volume mismatch is reported as a warning", async () => {
  const b = load("constrained_bracket");
  const res = await insertBundle(b, new FakeOnshape({ volume_mm3: b.local.volume_mm3 * 1.01 }), ctx);
  assert.ok(res.ok);
  assert.equal(res.volume.matches, false);
  assert.match(res.warnings.join("\n"), /differs from the file's/);
});

test("validation refuses broken bundles before anything is sent", async () => {
  const b = load("plate");
  const bad = structuredClone(b);
  bad.features[1].feature.parameters.push({ queryString: 'makeId("{{fid:Hole}}")' }); // a later feature
  bad.features[6] = { ...bad.features[6], name: bad.features[0].name }; // duplicate name (last feature)
  const v = validateBundle(bad);
  assert.ok(v.errors.some((e) => /refers to "Hole", which comes later/.test(e)));
  assert.ok(v.errors.some((e) => /used twice/.test(e)));
  assert.ok(validateBundle({ format: "other", features: [] }).errors.length >= 2);
  assert.ok(validateBundle(null).errors.length);
  const unknown = structuredClone(b);
  unknown.features[1].feature.parameters.push({ queryString: 'makeId("{{fid:Nope}}")' });
  assert.ok(validateBundle(unknown).errors.some((e) => /"Nope", which is not in the bundle/.test(e)));
  const o = new FakeOnshape();
  const res = await insertBundle(bad, o, ctx);
  assert.equal(res.ok, false);
  assert.equal(o.requests.length, 0);
});

test("quarterTurn and faceTheta", () => {
  const fx = [1, 0, 0];
  const fy = [0, 0, -1];
  assert.equal(quarterTurn([1, 0, 0], fx, fy), "0");
  assert.equal(quarterTurn([0, 0, -1], fx, fy), "90");
  assert.equal(quarterTurn([-1, 0, 0], fx, fy), "180");
  assert.equal(quarterTurn([0, 0, 1], fx, fy), "270");
  assert.equal(quarterTurn([1, 1e-12, 1e-9], fx, fy), "0");
  assert.equal(quarterTurn([-0.93, 0, 0.37], fx, fy), null);
  assert.equal(quarterTurn([0, 1, 0], fx, fy), null); // not in the plane
  assert.ok(Math.abs(faceTheta([Math.cos(0.5), 0, -Math.sin(0.5)], fx, fy) - (0.5 * 180) / Math.PI) < 1e-9);
});

test("rotateOdd by a quarter turn reproduces the 90° variant's geometry", () => {
  const b = load("face_sketches");
  for (const f of b.features.filter((x) => x.face)) {
    for (const k of ["90", "180", "270"]) {
      const turned = rotateOdd(f.face.odd, Number(k));
      const want = f.face.variants[k];
      assert.equal(turned.entities.length, want.entities.length);
      for (const [i, e] of turned.entities.entries()) {
        const w = want.entities[i];
        for (const key of ["pntX", "pntY", "dirX", "dirY", "xCenter", "yCenter", "radius"]) {
          if (key in w.geometry) assert.ok(Math.abs(e.geometry[key] - w.geometry[key]) < 1e-9, `${f.name} ${k} ${key}`);
        }
        for (const key of ["startParam", "endParam"]) {
          if (key in w) {
            const d = (((e[key] - w[key]) % (2 * Math.PI)) + 3 * Math.PI) % (2 * Math.PI) - Math.PI;
            assert.ok(Math.abs(d) < 1e-9, `${f.name} ${k} ${key}`);
          }
        }
      }
    }
  }
});

test("an odd-angle face is turned, sent without position dimensions, and flagged", async () => {
  const b = load("face_sketches");
  const a = 0.3;
  const o = new FakeOnshape({
    faceX: { "qCapEntity(makeId(": [Math.cos(a), Math.sin(a), 0], "vector(0.0, 0.0, 1.0)": [1, 0, 0], "vector(0.0, 1.0, 0.0)": [1, 0, 0] },
  });
  const res = await insertBundle(b, o, ctx);
  assert.ok(res.ok, res.error);
  assert.match(res.warnings.join("\n"), /"Top face sketch": placed on an angled face without position dimensions/);
});

test("simplify reads FeatureScript values", () => {
  assert.deepEqual(
    simplify({ btType: "x.BTFSValueArray", value: [{ btType: "x.BTFSValueNumber", value: 1 }, { btType: "x.BTFSValueString", value: "a" }] }),
    [1, "a"],
  );
  assert.deepEqual(
    simplify({ btType: "x.BTFSValueMap", value: [{ key: { value: "k" }, value: { btType: "x.BTFSValueNumber", value: 2 } }] }),
    { k: 2 },
  );
});

test("a run stopped by an ended sign-in continues where it stopped, without repeating anything", async () => {
  const b = load("plate");
  const o = new FakeOnshape({ volume_mm3: b.local.volume_mm3 });
  let calls = 0;
  const flaky = {
    post: async (p, body, q) => {
      if (p.endsWith("/features") && ++calls === 4) throw new StopError("auth", "Your sign-in has ended.");
      return o.post(p, body, q);
    },
    get: (p, q) => o.get(p, q),
  };
  const first = await insertBundle(b, flaky, ctx);
  assert.equal(first.ok, false);
  assert.equal(first.stop, "auth");
  assert.equal(first.built, 3);
  const second = await insertBundle(b, o, ctx, () => {}, { resume: first });
  assert.ok(second.ok, second.error);
  assert.equal(second.built, b.features.length - 3);
  assert.equal(o.variableStudios.length, 1);
  assert.deepEqual(o.features.map((f) => f.name), b.features.map((f) => f.name));
  assert.equal(second.volume.matches, true);
});

test("a Part Studio that already has parts gets no false shape warning", async () => {
  const b = load("plate");
  const o = new FakeOnshape({ volume_mm3: b.local.volume_mm3 });
  o.features.push({ featureId: "OLD1", name: "Existing extrude", body: {}, status: "OK" });
  const res = await insertBundle(b, o, ctx);
  assert.ok(res.ok, res.error);
  assert.equal(res.volume.hadParts, true);
  assert.doesNotMatch(res.warnings.join("\n"), /differs/);
});
