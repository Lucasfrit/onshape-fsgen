# fsgen reference

Detailed reference moved from the README: API budget, rules, feature catalog workflow, LLM backend, all
commands, the FS-Lite language, and Onshape behaviours measured while building fsgen.

## Onshape API budget

The EDU plan allows **2500 counted calls per year**. Onshape counts every 2xx/3xx response (each redirect hop
too); 4xx/5xx, browser use and public App Store apps are free ([Onshape API limits](https://onshape-public.github.io/docs/auth/limits/)).

- Every call is logged in `.fsgen_api_ledger.jsonl`; each command ends with `Onshape API calls this run: N`.
- `fsgen usage` shows used/remaining vs. the allocation; record Onshape's official count with
  `fsgen usage --set-official N` (e.g. from the FeatureScript MCP server's `get_api_usage`).
- `ONSHAPE_RUN_BUDGET` (default 60) or `--budget N` stops a run before it overspends.
- `tests/test_api_cost.py` runs the real client against a fake Onshape (`fsgen/costmodel.py`) and fails if a
  workflow gets more expensive. Use the fake for development, not the real API.

| operation | calls |
|---|---|
| new Part Studio | 1 |
| each feature (variable, sketch, extrude, …) | 1 |
| sketch on a part face | +1 (measures Onshape's axes on the face) |
| re-push unchanged script | 0 |
| re-push after editing a dimension/variable | 1 per changed feature + 1 status check |
| feature fails in Onshape | +1 (diagnosis); the fix updates it in place (1) |
| metrics (parts, volume, area) / Onshape render | 1 / 1 |
| export via API: STL / STEP | 1 / ~4 (or free from the Onshape UI) |

`generate` is **local-first**: the script is checked, built, repaired and reviewed with the local builder
(`fsgen/native/local.py`, matches Onshape's volume on the 7 reference parts measured there), then pushed to Onshape once and
confirmed with one massproperties call. Variables go into one Variable Studio (3 calls for any number;
`FSGEN_VARIABLES=tree` puts them in the feature tree instead, 1 call each). Measured: the pillow block
(9 features, 5 variables) cost 14 calls in total. Exports are opt-in (`--export step,stl`); local STEP/STL
are always written.

## General rules (`rules.md`)

`rules.md` holds the modelling rules, one instruction per bullet (e.g. *no Hole feature unless asked; holes are
sketch + extrude REMOVE*). It's sent with every request and checked in the review step. Edit it freely.

## Which features are available, and how new ones get added

`fsgen features` shows the catalog; `fsgen features <type>` shows one feature with its settable parameters.

| status | meaning |
|---|---|
| **verified** | used in a reference example in `examples/native/` that builds cleanly in Onshape; documented in the prompt with notes (`fsgen/native/catalog.json`) |
| **learned** | built successfully in Onshape during a `generate`/`studio push` run; the working call is saved in the catalog and shown to the model as an example from then on |
| **available** | present in Onshape's feature specs (all 98 standard features). The checker validates parameter ids, enum values and units offline, so the model can try it; success promotes it to *learned*, and failures are saved as notes |

Currently verified: Variable, Sketch, Extrude, Revolve, Fillet, Chamfer, Plane, Circular pattern, Mirror, Shell.

**Learning on the way (automatic):** the model may use any available feature. If Onshape builds it, it becomes
*learned*. If it fails, the Onshape error goes back to the model for a repair and is stored as a note.

**Promoting to verified (manual, when a feature matters):**
1. `fsgen features <type>` to see its parameters (and learned example/failures).
2. Write or copy a small script in `examples/native/` that uses it the way you want.
3. `fsgen studio push examples/native/<file>.fs --fresh --export` and check the part and tree in Onshape.
4. Add an entry with status `verified` and notes to `fsgen/native/catalog.json`; if it's a core feature, add it to
   the spec in `fsgen/native/prompts.py` (or to `FEW_SHOT`).

Parameter types the translator can set: enum, quantity (expressions with `#vars`), boolean, string, query,
feature list and arrays (e.g. loft profiles). Lookup tables (Hole standards), reference tables and part-studio
references stay at their Onshape defaults. `fsgen features --refresh` re-downloads the specs after Onshape updates.

## LLM backend

`fsgen generate` picks the LLM in this order:

1. `FSGEN_LLM_COMMAND` / `--backend command --llm-command "…"`: any LLM with a command-line tool (prompt on
   stdin, answer on stdout), e.g. `ollama run qwen2.5-coder:32b`, `gemini -p`, `llm -m <model>`.
2. `ANTHROPIC_API_KEY` (or an `ant auth login` profile): the Anthropic SDK with `claude-opus-5-5` (streaming,
   adaptive thinking, prompt caching, server-side refusal fallback); the review sees the preview image.
3. Otherwise the logged-in `claude` CLI (`claude -p`, no API key needed); it may use web search
   (`--no-web` to turn off) and reads the preview image with its Read tool.

In a chat, any coding assistant can be the designer instead: see `AGENTS.md`.

## Commands

| command | what it does |
|---|---|
| `fsgen generate "<request>" [--name N] [--paste] [--reviews 2] [--no-web] [--document URL]` | **native**: prompt → script → Onshape feature tree → repair/review → `out/native/<run>/` (script, STEP/STL, Onshape renders, transcripts) |
| `/make-part <description>` (in a Claude Code chat) | the chat designs `parts/<name>.fs` with the commands below; you steer, then paste or push |
| `fsgen studio paste script.fs` | custom feature to paste into a Feature Studio (0 calls; clipboard + optional Dropbox copy) |
| `fsgen studio bundle script.fs [--out F]` | part file for the Onshape app: the requests a push would send (0 calls), see "Feature bundles" |
| `fsgen studio tree script.fs [--out F]` / `fsgen studio from-tree file.json` | the feature tree as JSON for another CAD program, and back to a script (0 calls), see "Tree JSON" |
| `fsgen recognize part.step` | STEP → editable Part Studio script via featuretree recognition (0 calls) |
| `fsgen usage [--set-official N]` | API calls used/left |
| `fsgen spec` | print the instructions/spec the designer follows (rules, catalog, examples) |
| `fsgen studio check script.fs` | trace + build locally (0 calls): features, geometry report, errors, print check (overhangs flatter than 45° off the bed) |
| `fsgen studio build script.fs` | local build + STEP/STL/PNG in `out/<name>/` (0 calls) |
| `fsgen studio fit script.fs [--fit F]` | assembled-position check from `script.fit.toml` (0 calls): parts moved from the print layout into place, components (STEP files, cylinders, boxes), overlaps, and motions (hinge turned, part slid off) with free/snap/blocked/collides verdicts; writes `out/<name>/<name>_assembled.step`. Format: `fsgen/native/fit.py`, example: `examples/native/fit/` |
| `fsgen studio view script.fs [--fit F]` | interactive 3D viewer `out/<name>/<name>_view.html` (0 calls): print layout and, with a fit file, the assembly; hide parts, cut along X/Y/Z |
| `fsgen studio push script.fs [--name N] [--fresh] [--export] [--document URL]` | build/update the Part Studio incrementally (only from the first changed feature); `--document` (or `FSGEN_DOCUMENT`) builds in your own Onshape document instead of `fsgen-workspace` |
| `fsgen features [type] [--all] [--refresh]` | feature catalog / one feature's settable parameters |
| `fsgen generate --custom "<request>" [--cloud]` | older single-custom-feature mode with local OCCT build/repair/review |
| `fsgen run part.fs [-p name=value] [--png]` | local build + STEP/STL (+ 4-view PNG) |
| `fsgen watch part.fs` | rebuild on save, live three.js viewer at http://127.0.0.1:8765 |
| `fsgen push part.fs [-p ...]` | upload to Onshape, regenerate, diff against local, export (`--formats step,stl,x_t`) |
| `fsgen eval part.fs` | Onshape error messages with source line numbers |
| `fsgen compare examples/compat/*.fs` | local engine vs Onshape on volume / area / body count / bbox |
| `pytest` | language tests + compat regression against Onshape-measured golden values |

The Onshape side uses one document (`fsgen-workspace`, id stored in `.fsgen_workspace.json`) with a Feature
Studio `Gen`, a Part Studio holding a single instance of the generated feature, and an empty `Eval` Part Studio.

## Feature bundles (`fsgen studio bundle`, format `fsgen-feature-bundle/1`)

`fsgen studio bundle part.fs [--name N] [--out file.json] [--variables studio|tree]` traces and builds the script
locally and writes the requests `studio push` would send to a new Part Studio, in order (0 Onshape calls). A tool
with its own way into Onshape inserts them one by one and gets the same native tree. `tests/bundles/` holds golden
bundles of three examples; `tests/test_bundle.py` checks that a bundle equals what a push sends on the fake server.

```json
{"format": "fsgen-feature-bundle/1", "name": "Bracket", "fsgenVersion": "0.2.0", "featureScriptVersion": "3083",
 "script": "part.fs",
 "variableStudio": {"name": "Bracket variables", "variables": [{"name": "width", "expression": "60 mm",
                    "type": "LENGTH", "description": ""}]},
 "features": [{"name": "Profile", "type": "newSketch", "line": 14, "feature": {"btType": "BTMSketch-151"},
               "withoutDims": {"btType": "BTMSketch-151"}, "face": null}],
 "local": {"parts": 1, "volume_mm3": 7077.2567, "area_mm2": 3603.9, "bbox_mm": [0, 0, 0, 60, 40, 10]}}
```

Inserting it the way `push_trace` does:

1. **Variables** (`variableStudio` not null; `--variables tree` makes them `assignVariable` features at the start of
   `features` instead): `POST variables/d/{did}/w/{wid}/variablestudio` `{"name": …}` → element id;
   `POST variables/d/{did}/w/{wid}/e/{vsEid}/variables` with the `variables` array;
   `POST variables/d/{did}/w/{wid}/e/{partStudioEid}/variablestudioreferences`
   `{"references": [{"referenceElementId": vsEid, "entireVariableStudio": true}]}` (no referenceDocumentId in the
   same document: that gives a 500).
2. **Features** in order: `POST partstudios/d/{did}/w/{wid}/e/{eid}/features` `{"feature": <feature>}`. Bodies refer
   to earlier features by tokens `{{fid:NAME}}` (in query strings `makeId("{{fid:Base}}")`, in feature lists
   `"featureIds": ["{{fid:Hole}}"]`): replace each with the `featureId` Onshape returned for the bundle feature
   named NAME. A token always names an earlier feature. Default planes and the origin are never tokens.
   Variables in tree mode are named by Onshape's template, so key the returned ids by the bundle's `name`.
3. **Status**: if a sketch comes back with a `featureStatus` other than OK, post `withoutDims` to
   `…/features/featureid/{fid}` as `{"feature": {…, "featureId": fid}}`: geometry kept, driving dimensions
   dropped, as push does. `line` is the script line of the call, for error messages.
4. **Face sketches** (`face` not null): coordinates are in fsgen's frame on the face (`fsgenX`, `fsgenY`, world
   axes), Onshape's x-axis there depends on how the face was made. Measure it with evaluateFeatureScript
   (`evPlane(context, { "face" : <planeQuery with tokens replaced> }).x`, with `rollbackBarIndex` = the sketch's
   position if later features exist), take `theta = atan2(X·fsgenY, X·fsgenX)` in degrees and send
   `face.variants[theta]` (`variantsWithoutDims[theta]` as the fallback) for 0, 90, 180 or 270 (within 1e-6).
   Otherwise `face.odd` is the sketch in fsgen's frame with no position dimensions and no horizontal/vertical
   relations: rotate its geometry by -theta (line points and directions, circle and arc centres, arc parameters
   -theta, point x/y) before sending it. `feature` equals `variants["0"]`.
5. **Check** (optional): compare the Part Studio's mass properties with `local`.

## Tree JSON (`fsgen studio tree`, format `fsgen-tree/1`)

`fsgen studio tree part.fs [--name N] [--out file.json]` (`--out -`: the JSON on stdout, messages on stderr; the same
for `bundle` and `from-tree`) writes the script's feature tree as JSON that another CAD
program can open as editable features (0 Onshape calls). It is written for Shapetree's File > Open, so a tree an AI
writes for fsgen opens in Shapetree. `fsgen studio from-tree file.json [--out part.fs]` turns such a file back into
a script. `tests/test_tree.py` checks that script → tree → script builds the same part for every example, and
`tests/trees/` holds golden trees.

Covered: variables, offset planes, sketches on Top/Front/Right and on offset planes, extrudes (BLIND / THROUGH_ALL,
symmetric, second direction, scope), revolves, lofts, helices, sweeps, fillets, equal-offset chamfers, shells,
sketches on part faces, and feature mirrors and linear / circular feature patterns: every example in
`examples/native/` comes out whole. At the first other feature the tree stops (`stoppedAt`: name, type, script line, reason); the features before it are
in the file.

```json
{"format": "fsgen-tree/1", "name": "Bracket", "fsgenVersion": "0.2.0", "script": "bracket.fs",
 "units": {"length": "mm", "angle": "deg"},
 "variables": [{"name": "width", "type": "LENGTH", "expression": "60 mm", "value": 60.0, "description": ""}],
 "features": [
  {"type": "sketch", "name": "Profile", "line": 14, "plane": "Top", "constraintsFrom": "script",
   "entities": [{"id": "l1", "kind": "line", "start": [0.0, 0.0], "end": [60.0, 0.0], "construction": false, "of": null},
                {"id": "c1", "kind": "circle", "center": [40.0, 4.0], "radius": 3.0, "construction": false, "of": null}],
   "constraints": [{"id": "k7", "type": "COINCIDENT", "first": "l1.start", "second": "origin"},
                   {"id": "d6", "type": "DISTANCE", "first": "c1.center", "second": "origin", "direction": "HORIZONTAL",
                    "value": {"expression": "#width - 20 mm", "value": 40.0}}]},
  {"type": "extrude", "name": "Bracket", "line": 41, "sketch": "Profile", "regions": {"kind": "outer"},
   "operation": "NEW", "endBound": "BLIND", "depth": {"expression": "#thickness", "value": 10.0},
   "oppositeDirection": false, "symmetric": false, "scope": null, "secondDirection": null}],
 "stoppedAt": null}
```

- Values: lengths in mm, angles in degrees; every quantity is `{expression, value}` with the expression in Onshape
  syntax (`#name`, `mm`, `deg`, `+ - * / ^`, sqrt/abs/sin/cos/tan) and the value it has with the variables' values.
- Sketch coordinates are in Onshape's frame of the plane: Top x +X, y +Y; Front x +X, y +Z; Right x +Y, y +Z. A
  sketch's `plane` is Top/Front/Right or the name of a plane feature; an offset plane has its base plane's frame,
  with the origin projected onto it.
- Plane: `{type: "plane", name, base, offset, oppositeDirection}`; `base` is Top/Front/Right or an earlier plane.
- A sketch on a part face has `plane` `"face"` and `face` = `{query, point, origin, normal, x, y}`: the script's face
  query, a world point (mm) inside the face, and fsgen's frame on it (origin = the world origin projected onto the
  face, `x`/`y` world axes; see "face sketch coordinates" in `fsgen spec`). Coordinates and dimensions to `"origin"`
  are in that frame. Other sketches have `face` null.
- Shell: `faces` `{query, picks}` (one `{point, surface}` per removed face, a world point inside it), `thickness`,
  `oppositeDirection` (false: hollow inward).
- Entities: `line` (start, end), `circle` (center, radius), `arc` (start, mid, end, center, radius; start/end as the
  script wrote them), `point` (position); `construction`; `of` = the skRectangle/skPolyline/skRegularPolygon a
  segment came from (ids `r.bottom` …, `p.0` …).
- Constraints: every constraint a push sends for the sketch. `constraintsFrom` `"script"`: the script's own
  skConstraint calls plus the corners and sides inside each rectangle/polyline. `"fsgen"`: the script had none and
  these are the ones fsgen generates (shared ends coincident, rectangle H/V and size, circle diameters, vertices
  dimensioned from the origin), so an AI's sketch also opens constrained and driven by the variables. Types and refs
  as for skConstraint (`second` `"origin"` = the sketch origin; `direction` for DISTANCE).
- Extrude `regions`: `{"kind": "all"}`, `{"kind": "outer"}` (qSketchRegion(sketch, true)) or
  `{"kind": "points", "points": [[x, y, z] mm …]}` (the regions containing those world points). `scope`: null (all
  bodies) or the names of the features whose bodies an ADD/REMOVE/INTERSECT acts on. A body belongs to the feature
  that created it (operation NEW, or a pattern instance); ADD/REMOVE/INTERSECT change bodies but make none, so a
  scope names NEW features in practice. `depth` is null for
  THROUGH_ALL; `secondDirection`: null or `{endBound, depth}`.
- Revolve: `sketch`, `regions` as for extrudes, `axis` = `{query, line: {origin mm, direction}, sketchLine}` where
  `sketchLine` is `{sketch, entity}` when the axis is a line of a sketch in the tree (usually a construction line),
  `full` (true: 360°) or `angle` `{expression, value}`, `symmetric`, `oppositeDirection`, `operation`, `scope`.
- Fillet / chamfer: `edges` = `{query, picks}`: `query` is the script's query (feature ids as `id + "Name"`), `picks`
  one `{point, curve}` per edge with a world point (mm) in the middle of the edge on the part as it is just before
  the feature, from fsgen's local build, and the curve type (`line`, `circle`, `arc`, …). `radius` / `width`
  `{expression, value}`; `tangentPropagation`. Chamfers: equal offsets only.
- Loft: `profiles` = `[{sketch, regions}, …]` in order, `operation`, `scope` (solid lofts without guides or end
  conditions).
- Helix: `axisType` (CIRCLE: around a sketch circle; AXIS), `reference` `{query, sketchEntity: {sketch, entity}}`
  (the circle or axis), `pathType` (TURNS, PITCH, TURNS_PITCH), `revolutions` / `helicalPitch` / `height` as given,
  `handedness` CW/CCW, optional `startAngle`, `startRadius`, `startType`, `endType`, `oppositeDirection`; `world` is
  the helix it makes: `{origin, direction, start (point, mm), turns, pitch (mm), clockwise}`.
- Sweep: `sketch` + `regions` (the profile), `path` `{query, feature}` (`feature`: the helix or other feature whose
  edges are the path), `operation`, `scope` (solid sweeps without profile control, twist or scale).
- Mirror / linearPattern / circularPattern (feature patterns, geometry re-applied): `features` = names of earlier
  extrudes, revolves or patterns to repeat. Mirror: `plane` `{query, origin mm, normal}`. Linear: `direction`
  `{query, vector}`, `distance`, `count` (instances including the original), `oppositeDirection`. Circular: `axis`
  `{query, line: {origin, direction}}`, `angle`, `count`, `equalSpace`, `oppositeDirection`. Counts are
  `{expression, value}` like other quantities.
- The geometry is where the constraints put it. A program with a sketch solver may change a variable and re-solve;
  `from-tree` writes the geometry as given, so the checks there need values that match it.

## What FS-Lite supports

FS-Lite is the language of the older single-custom-feature mode (`fsgen run`, `push`, `eval`, `generate --custom`),
not of Part Studio scripts; for those see `fsgen spec` and [CAPABILITIES.md](CAPABILITIES.md).

See `fsgen/prompts.py` (the spec the LLM gets) for the full list. In short:

- **Language:** var/const, functions and lambdas, if/for/for-in/while, arrays and maps with value semantics,
  unit-checked arithmetic (`millimeter`, `degree`, …), vectors, `~` string concatenation, `throw`/`try`.
- **Parameters:** `isLength` / `isInteger` / `isAngle` / `isReal` with bound specs, and boolean/string
  parameters. Their defaults drive local runs, and they're sent as feature parameters on push.
- **Sketch:** `newSketchOnPlane`, `skLineSegment`, `skArc`, `skCircle`, `skEllipse`, `skRectangle`,
  `skPolyline`, `skRegularPolygon`, `skSolve`, regions with `filterInnerLoops`.
- **Ops:** `opExtrude` (BLIND / THROUGH_ALL, start bound), `opRevolve`, `opBoolean`, `opFillet`,
  `opChamfer` (equal offsets), `opShell`, `opTransform`, `opPattern`, `opDeleteBodies`, `fCuboid`,
  `fCylinder`, `fCone`.
- **Queries:** `qCreatedBy` with provenance tracked through booleans and fillets via OCCT history,
  `qSketchRegion`, `qUnion`/`qSubtraction`/`qIntersection`, `qOwnedByBody`, `qGeometry`, `qParallelEdges`,
  `qCoincidesWithPlane`, `qContainsPoint`, `qClosestTo`, `qFarthestAlong`, `qLargest`/`qSmallest`,
  `qAdjacent`, `qCapEntity` / `qNonCapEntity`, `qParallelPlanes`, `evVolume` / `evArea` / `evBox3d`, and more.
- **Not supported (yet):** sweep, helix, draft, UP_TO bounds, sketch constraints, `extrude()`-style
  std features, enums/type declarations, other Part Studios, and non-planar `newSketch`.

## Onshape behaviours measured while building this (all reproduced locally)

| topic | finding |
|---|---|
| `plane(o, n)` default x | x = normalize(cross(A, n)): A = X if \|n.y\| is largest, Z if \|n.x\|, Y if \|n.z\| (ties y > x > z) |
| `XZ_PLANE` | normal +Y, **x = +Z** (sketch u → world Z, v → world X) |
| `opBoolean` UNION | `targets` are **ignored** unless `"targetsAndToolsNeedGrouping" : true`; only tools merge |
| `opBoolean` INTERSECTION | tools only; passing `targets` → `BOOLEAN_BAD_INPUT` |
| `opRevolve` `angleBack` | sweep runs from **+angleBack** to angleForward (positive sense, wraps): (90°, 30°) gives a 60° wedge |
| `opShell` | positive thickness grows **outward** with sharp corners |
| `fSphere` | `center` must be a vertex Query, not a point |
| Feature Studio compile errors | not exposed by the REST API (empty `featurespecs` only). `evalFeatureScript` returns messages + lines, so `fsgen` rebuilds the feature body as a lambda for diagnostics |
| Variable feature names | the UI names them with the template `###name = #value` and fills a hidden `value` parameter; a literal name like `#width` shows as "?" in the tree |
| omitted feature parameters | not always defaulted by the API: `cPlane` without `cplaneType` fails (`REGEN_ERROR`). fsgen sends complete parameter sets |
| feature errors | featureState has no message; `getFeatureError(context, makeId(fid))` via evalFeatureScript gives e.g. `FILLET_SELECT_EDGES` + faulty parameters |
| default planes | Top: x→+X, y→+Y (normal +Z); Front: x→+X, y→+Z (normal −Y); Right: x→+Y, y→+Z (normal +X) |
| `qParallelEdges` | signature is `(edges, directionVector)` |
| operation ids | all ops under one parent id must be contiguous ("Parent Id … used at two non-contiguous points") — enforced locally |
| in-document custom features | always use the latest Feature Studio code: a stale feature instance keeps generating geometry |
| `/boundingboxes` | not tight on curved geometry (use volume/area for comparisons) |
| API quotas | per endpoint and daily (EDU account): `GET …/features` was exhausted for ~24 h after a bulk scan; eval had ~30 calls left. Local first, cloud on demand |

Compat suite status: all 11 files in `examples/compat/` match Onshape (body count, volume and area to
1e-4 relative, bbox enclosed), including two real-world Feature Studios.

> Note on `examples/compat/user_project_box.fs` (a real-world Feature Studio): its `joinBosses` union passes the
> box as `targets` without `targetsAndToolsNeedGrouping`, so in Onshape the four bosses stay **separate
> bodies** (5 parts) and the screw holes only cut the box. The local engine reproduces this and prints a warning.

