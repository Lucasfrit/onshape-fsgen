// Inserts an fsgen feature bundle (format "fsgen-feature-bundle/1", docs/REFERENCE.md "Feature bundles") into an Onshape Part Studio,
// one feature at a time, the way `fsgen studio push` does (fsgen/native/build.py: push_trace).
//
// Runs in the browser (the app panel) and in Node (tests). `api` is any object with
//   post(path, body, query?) -> parsed JSON      get(path, query?) -> parsed JSON
// where `path` is relative to /api/v10/ and errors are thrown.

export const FORMAT = "fsgen-feature-bundle/1";
const OK_STATES = new Set(["OK", "INFO", "WARNING"]);
const QUARTERS = ["0", "90", "180", "270"];

// ------------------------------------------------------------------------------------------------ validation

/** Every string inside `value` (keys excluded). */
function* strings(value) {
  if (typeof value === "string") {
    yield value;
  } else if (Array.isArray(value)) {
    for (const v of value) yield* strings(v);
  } else if (value && typeof value === "object") {
    for (const v of Object.values(value)) yield* strings(v);
  }
}

// fsgen writes a reference to an earlier feature as {{fid:NAME}} (in queries makeId("{{fid:Base}}"), in feature
// lists "featureIds": ["{{fid:Hole}}"]); the app replaces it with the feature id Onshape returned for NAME.
const TOKEN = /\{\{fid:([^{}]*)\}\}/g;

function refsIn(value) {
  const out = new Set();
  for (const s of strings(value)) for (const m of s.matchAll(TOKEN)) out.add(m[1]);
  return out;
}

function bodiesOf(f) {
  const bodies = [f.feature, f.withoutDims];
  if (f.face) {
    bodies.push(f.face.planeQuery, f.face.odd);
    for (const k of QUARTERS) bodies.push(f.face.variants?.[k], f.face.variantsWithoutDims?.[k]);
  }
  return bodies.filter((b) => b !== undefined && b !== null);
}

/**
 * Check a parsed bundle before anything is sent.
 * Returns {errors, warnings, summary}; insert only when errors is empty.
 */
export function validateBundle(bundle) {
  const errors = [];
  const warnings = [];
  if (!bundle || typeof bundle !== "object") {
    return { errors: ["The file is not a JSON object."], warnings, summary: null };
  }
  if (bundle.format !== FORMAT) {
    errors.push(`Unknown format "${bundle.format}" (this app reads "${FORMAT}").`);
  }
  const features = Array.isArray(bundle.features) ? bundle.features : null;
  if (!features || features.length === 0) {
    errors.push("The bundle has no features.");
    return { errors, warnings, summary: null };
  }
  const seen = new Set();
  const all = new Set(features.map((f) => f && f.name));
  features.forEach((f, i) => {
    const where = `feature ${i + 1}${f && f.name ? ` "${f.name}"` : ""}`;
    if (!f || typeof f.name !== "string" || !f.name) {
      errors.push(`${where} has no name.`);
      return;
    }
    if (seen.has(f.name)) errors.push(`${where}: the name is used twice, so references to it are ambiguous.`);
    const face = f.face;
    if (face) {
      if (typeof face.planeQuery !== "string") errors.push(`${where}: face sketch without a face query.`);
      if (!isVec3(face.fsgenX) || !isVec3(face.fsgenY)) errors.push(`${where}: face sketch without fsgen's axes.`);
      for (const k of QUARTERS) {
        if (!face.variants || !face.variants[k]) errors.push(`${where}: face sketch is missing the ${k}° variant.`);
      }
    }
    if (!f.feature || typeof f.feature !== "object" || !f.feature.btType) {
      errors.push(`${where} has no feature body.`);
    }
    for (const ref of refsIn(bodiesOf(f))) {
      if (seen.has(ref)) continue;
      if (ref === f.name) errors.push(`${where} refers to itself.`);
      else if (all.has(ref)) errors.push(`${where} refers to "${ref}", which comes later in the tree.`);
      else errors.push(`${where} refers to "${ref}", which is not in the bundle.`);
    }
    seen.add(f.name);
  });
  const vs = bundle.variableStudio;
  if (vs && (!Array.isArray(vs.variables) || typeof vs.name !== "string")) {
    errors.push("variableStudio needs a name and a variables list.");
  }
  const faces = features.filter((f) => f && f.face).length;
  const summary = {
    name: bundle.name || "(unnamed)",
    generator: bundle.fsgenVersion ? `fsgen ${bundle.fsgenVersion}` : null,
    featureScriptVersion: bundle.featureScriptVersion || null,
    features: features.length,
    sketches: features.filter((f) => f && f.type === "newSketch").length,
    faceSketches: faces,
    variables: vs && Array.isArray(vs.variables) ? vs.variables.length : 0,
    localVolume: bundle.local && typeof bundle.local.volume_mm3 === "number" ? bundle.local.volume_mm3 : null,
  };
  if (faces) warnings.push(`${faces} sketch(es) on part faces: the app measures each face first (1 extra request each).`);
  return { errors, warnings, summary };
}

// ------------------------------------------------------------------------------------------------ helpers

/**
 * Deep copy of `value` with every {{fid:NAME}} token replaced by ids[NAME]. A token whose feature has not been
 * inserted yet is an error (validateBundle rules that out for well-formed bundles).
 */
export function substitute(value, ids) {
  if (typeof value === "string") {
    return value.replace(TOKEN, (tok, name) => {
      if (!Object.prototype.hasOwnProperty.call(ids, name)) throw new Error(`"${name}" is referenced before it exists.`);
      return ids[name];
    });
  }
  if (Array.isArray(value)) return value.map((v) => substitute(v, ids));
  if (value && typeof value === "object") {
    const out = {};
    for (const [k, v] of Object.entries(value)) out[k] = substitute(v, ids);
    return out;
  }
  return value;
}

/** FeatureScript values from evalFeatureScript as plain JSON (same as fsgen/cloud.py: _simplify). */
export function simplify(v) {
  if (v && typeof v === "object" && !Array.isArray(v)) {
    const t = v.btType || "";
    if (t.endsWith("BTFSValueArray")) return v.value.map(simplify);
    if (t.endsWith("BTFSValueMap")) {
      const out = {};
      for (const e of v.value) out[simplify(e.key)] = simplify(e.value);
      return out;
    }
    if ("value" in v) return simplify(v.value);
  }
  return v;
}

const isVec3 = (v) => Array.isArray(v) && v.length === 3 && v.every((c) => typeof c === "number" && Number.isFinite(c));
const dot = (a, b) => a[0] * b[0] + a[1] * b[1] + a[2] * b[2];

/**
 * Which pre-rotated variant of a face sketch matches Onshape's x-axis on that face.
 * theta = atan2(X . y, X . x) with X Onshape's measured x and x/y fsgen's sketch axes (docs/BUNDLE.md).
 * Returns "0" | "90" | "180" | "270", or null when the face is at an odd angle.
 */
export function quarterTurn(measuredX, fx, fy) {
  const c = dot(measuredX, fx);
  const s = dot(measuredX, fy);
  const n = Math.hypot(c, s);
  if (!(n > 0.5)) return null; // x is not in the sketch plane: something is wrong with the face
  const theta = ((Math.atan2(s, c) * 180) / Math.PI + 360) % 360;
  for (const k of QUARTERS) {
    let d = Math.abs(theta - Number(k));
    d = Math.min(d, 360 - d);
    if (d < 1e-4) return k;
  }
  return null;
}

/** theta in degrees, as defined for face sketches: atan2(X . fsgenY, X . fsgenX), in [0, 360). */
export function faceTheta(measuredX, fx, fy) {
  return ((Math.atan2(dot(measuredX, fy), dot(measuredX, fx)) * 180) / Math.PI + 360) % 360;
}

/**
 * A face sketch at an odd angle: `face.odd` is in fsgen's frame with no position dimensions and no H/V relations;
 * turn its geometry by -theta (docs/REFERENCE.md). Throws for geometry it doesn't know how to turn.
 */
export function rotateOdd(odd, thetaDeg) {
  const a = (-thetaDeg * Math.PI) / 180;
  const c = Math.cos(a);
  const s = Math.sin(a);
  const rot = (x, y) => [x * c - y * s, x * s + y * c];
  const out = structuredClone(odd);
  for (const e of out.entities || []) {
    if (e.btType === "BTMSketchPoint-158") {
      [e.x, e.y] = rot(e.x, e.y);
      continue;
    }
    const g = e.geometry || {};
    if (g.btType === "BTCurveGeometryLine-117") {
      [g.pntX, g.pntY] = rot(g.pntX, g.pntY);
      [g.dirX, g.dirY] = rot(g.dirX, g.dirY);
    } else if (g.btType === "BTCurveGeometryCircle-115") {
      [g.xCenter, g.yCenter] = rot(g.xCenter, g.yCenter);
      // fsgen keeps the circle's xDir at (1, 0) and turns arcs through their parameters
      if (typeof e.startParam === "number") e.startParam += a;
      if (typeof e.endParam === "number") e.endParam += a;
    } else {
      throw new Error(`cannot turn sketch geometry of type ${g.btType || e.btType}`);
    }
  }
  return out;
}

// ------------------------------------------------------------------------------------------------ insertion

function fsString(s) {
  return JSON.stringify(String(s));
}

async function measureFaceX(api, ctx, query) {
  const script =
    "function(context is Context, queries) { var p = evPlane(context, { \"face\" : " + query + " }); " +
    "return [p.x[0], p.x[1], p.x[2]]; }";
  const r = await api.post(`partstudios/d/${ctx.did}/w/${ctx.wid}/e/${ctx.eid}/featurescript`, { script });
  const v = simplify(r && r.result);
  if (!Array.isArray(v) || v.length !== 3 || !v.every((c) => typeof c === "number")) return null;
  return v;
}

async function featureError(api, ctx, fid) {
  const script =
    "function(context is Context, queries) { var e = getFeatureError(context, makeId(" + fsString(fid) + ")); " +
    "return e == undefined ? \"\" : toString(e); }";
  try {
    const r = await api.post(`partstudios/d/${ctx.did}/w/${ctx.wid}/e/${ctx.eid}/featurescript`, { script });
    const v = simplify(r && r.result);
    return typeof v === "string" ? v : "";
  } catch {
    return "";
  }
}

/**
 * Insert `bundle` into the Part Studio ctx = {did, wid, eid}. Features go before the rollback bar (normally the
 * end of the tree). `log(line)` reports progress. Never throws for Onshape feature failures: returns
 * {ok, built, requests, warnings, error, ids, volume}.
 */
export async function insertBundle(bundle, api, ctx, log = () => {}) {
  const res = { ok: false, built: 0, requests: 0, warnings: [], error: null, ids: {}, volume: null };
  const { errors } = validateBundle(bundle);
  if (errors.length) {
    res.error = errors.join("\n");
    return res;
  }
  const counted = {
    post: async (p, b, q) => { res.requests++; return api.post(p, b, q); },
    get: async (p, q) => { res.requests++; return api.get(p, q); },
  };
  const ps = `partstudios/d/${ctx.did}/w/${ctx.wid}/e/${ctx.eid}`;
  const ids = res.ids;
  try {
    const vs = bundle.variableStudio;
    if (vs && vs.variables.length) {
      const created = await counted.post(`variables/d/${ctx.did}/w/${ctx.wid}/variablestudio`, { name: vs.name });
      const vsEid = created && created.id;
      if (!vsEid) throw new Error("Onshape did not return the new Variable Studio's id.");
      await counted.post(`variables/d/${ctx.did}/w/${ctx.wid}/e/${vsEid}/variables`, vs.variables);
      // same document: no referenceDocumentId (sending it gives a 500, docs/FINDINGS.md)
      await counted.post(`variables/d/${ctx.did}/w/${ctx.wid}/e/${ctx.eid}/variablestudioreferences`, {
        references: [{ referenceElementId: vsEid, entireVariableStudio: true }],
      });
      log(`OK      Variable Studio "${vs.name}" (${vs.variables.length} variables)`);
    }

    for (const f of bundle.features) {
      let body = f.feature;
      let fallback = f.withoutDims || null;
      if (f.face) {
        const query = substitute(f.face.planeQuery, ids);
        const x = await measureFaceX(counted, ctx, query);
        if (!x) {
          res.error = `Could not measure the face of sketch "${f.name}"${f.line ? ` (script line ${f.line})` : ""}.`;
          return res;
        }
        const k = quarterTurn(x, f.face.fsgenX, f.face.fsgenY);
        if (k !== null) {
          body = f.face.variants[k];
          fallback = (f.face.variantsWithoutDims && f.face.variantsWithoutDims[k]) || null;
        } else {
          const theta = faceTheta(x, f.face.fsgenX, f.face.fsgenY);
          try {
            body = rotateOdd(f.face.odd, theta);
          } catch (e) {
            res.error = `Sketch "${f.name}" lies on a face at ${theta.toFixed(3)}° to fsgen's frame and ${e.message}. ` +
              "Push this part with `fsgen studio push` instead.";
            return res;
          }
          fallback = null;
          res.warnings.push(`sketch "${f.name}": its face is at ${theta.toFixed(3)}° to fsgen's frame, so it was turned ` +
            "and sent without position dimensions (variables won't move it)");
        }
      }
      let r = await counted.post(`${ps}/features`, { feature: substitute(body, ids) });
      const fid = r && r.feature && r.feature.featureId;
      if (!fid) throw new Error(`Onshape did not return a feature id for "${f.name}".`);
      let status = (r.featureState && r.featureState.featureStatus) || "UNKNOWN";
      if (status !== "OK" && fallback) {
        // keep the geometry, drop the dimensions, in place (as push does)
        r = await counted.post(`${ps}/features/featureid/${fid}`, {
          feature: { ...substitute(fallback, ids), featureId: fid },
        });
        const s2 = (r.featureState && r.featureState.featureStatus) || "UNKNOWN";
        res.warnings.push(`sketch "${f.name}": constraints gave ${status}, kept the geometry without dimensions (now ${s2})`);
        status = s2;
      }
      ids[f.name] = fid;
      log(`${status.padEnd(7)} ${String(f.type || "").padEnd(16)} ${f.name}`);
      if (status === "ERROR" || !OK_STATES.has(status)) {
        const why = await featureError(counted, ctx, fid);
        res.error =
          `Feature "${f.name}" (${f.type}${f.line ? `, script line ${f.line}` : ""}) failed in Onshape` +
          (why ? `: ${why}` : ".") +
          " It is left in the tree so you can see it; features after it were not inserted.";
        return res;
      }
      if (status !== "OK") res.warnings.push(`feature "${f.name}" finished with status ${status}`);
      res.built++;
    }

    try {
      const mp = await counted.get(`${ps}/massproperties`, { massAsGroup: "false" });
      const bodies = (mp && mp.bodies) || {};
      let vol = 0;
      let parts = 0;
      for (const [k, v] of Object.entries(bodies)) {
        if (k === "-all-") continue;
        parts++;
        vol += ((v.volume && v.volume[0]) || 0) * 1e9;
      }
      res.volume = { onshape_mm3: Math.round(vol * 1000) / 1000, parts, local_mm3: null, matches: null };
      const local = bundle.local && bundle.local.volume_mm3;
      if (typeof local === "number") {
        res.volume.local_mm3 = local;
        res.volume.matches = Math.abs(vol - local) <= Math.max(1e-3, 1e-5 * Math.abs(local));
        if (!res.volume.matches) {
          res.warnings.push(`volume in Onshape ${res.volume.onshape_mm3} mm³ differs from fsgen's local build ${local} mm³`);
        }
      }
    } catch (e) {
      res.warnings.push(`could not read the volume: ${e.message || e}`);
    }
    res.ok = true;
    return res;
  } catch (e) {
    res.error = String((e && e.message) || e);
    return res;
  }
}
