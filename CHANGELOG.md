# Changelog

## Unreleased

### Added

- **Sketch constraints and dimensions in the script.** `skConstraint(sk, "id", { "constraintType" :
  ConstraintType.X, "localFirst" : …, "localSecond" : …, "length" | "angle" : … })` and `skPoint`, plain
  FeatureScript. Coincident, horizontal, vertical, parallel, perpendicular, tangent, equal, concentric, midpoint,
  fix; distance (minimum, horizontal, vertical), length, radius, diameter, angle; the origin as `externalSecond`.
  `studio check` checks every constraint against the drawn geometry and prints the degrees of freedom left. A push
  sends the script's constraints instead of generated ones, so a sketch exported from another CAD program keeps
  its designer's relations and dimensions (with live `#variables`). Paste and the local build keep the geometry as
  drawn. Example: `examples/native/constrained_bracket.fs`. Written for Local Shape's Onshape export.
- **Feature bundles** (`fsgen studio bundle`): the requests a push would send, written to a JSON file with 0 calls,
  for an app that inserts them itself (an Onshape App Store app's calls don't count against the allocation).
  Features refer to earlier ones by `{{fid:NAME}}` tokens; face sketches carry four pre-turned variants. Format in
  `docs/REFERENCE.md`; golden bundles in `tests/bundles/`.
- **Tree JSON** (`fsgen studio tree`, `fsgen studio from-tree`): the feature tree as documented JSON (variables,
  sketches with every constraint a push would send, extrudes) for another CAD program to open as editable features,
  written for Shapetree's File > Open, and back to a script. Every example round-trips to the same part; AI-written
  sketches come out fully constrained with fsgen's generated constraints. Revolves, fillets and chamfers carry
  their axis and edges as the script's query and as world points from the local build; offset planes, mirrors,
  linear/circular feature patterns, shells, sketches on part faces, lofts, helices and sweeps are covered too: all
  11 examples come out whole and rebuild the same part. Format in `docs/REFERENCE.md`; golden
  trees in `tests/trees/`.

### Fixed

- `fsgen generate --paste` works without Onshape API keys (it makes no calls, but stopped with a traceback). A push
  without keys now says so in one line, before the AI is asked.
- `build123d` is held below 0.14 (tested on 0.13): 0.15 changed the `Compound()` signature, which broke the fit check, the viewer and STEP
  recognition (5 tests failed with 0.15; all pass with 0.13).
- The wheel now contains `fsgen/native/featurespecs.json` and `catalog.json`; an installed (non-editable) fsgen
  failed on import without them. `fsgen spec` and `recognize` still read files from a source checkout
  (`examples/`, `rules.md`, `third_party/`).

## 0.2.0 (2026-10-10)

### Added

- **Sketches on part faces.** Pick the face by feature (`qCapEntity`, `qNonCapEntity` + `qParallelPlanes`).
  Coordinates start at the world origin projected onto the face, with the axes of the parallel default plane.
  The push measures Onshape's axes on that face (1 extra call per face sketch) and dimensions every point to the
  origin, so variables move the sketch. Paste export and local builder use the same frame.
  Example: `examples/native/face_sketches.fs`.
- **`--document <Onshape URL>`** (or `FSGEN_DOCUMENT`) on `studio push` and `generate`: build in an existing
  document instead of `fsgen-workspace`.
- **Fit check** (`fsgen studio fit`): moves printed parts into their assembled position, adds real components
  (STEP files, pins, wires) and reports overlaps, hinge and slide motions and snap fits. 0 calls.
- **3D viewer** (`fsgen studio view`): one HTML file with the print layout and the assembly; hide parts, cut
  along X/Y/Z.
- **Print check** in `studio check` / `build`: downward faces flatter than 45° that are not on the bed.
- Local engine: `qCapEntity`, `qNonCapEntity`, `qParallelPlanes`.

### Changed

- Variables now drive every line, polyline and arc point (before: only rectangles, circles and explicit
  dimensions), on default planes, offset planes and part faces.
- Feature patterns use "Reapply features" (`fullFeaturePattern`) by default; set it to `false` to copy geometry.
- A variable change no longer re-sends dimensioned face sketches.
- The spec tells the AI to pick faces by feature: point-based queries are stored as fixed numbers in Onshape and
  lose their face when a variable moves it.
- README: custom features vs. native trees, comparison with the Onshape MCP servers, public example document with
  the prompts and call costs.

### Fixed

- Mirrored or patterned ADD extrudes failed in Onshape with `PATTERN_SWITCH_TO_PER_INSTANCE`.
- Local builder: a query for edges could return the sketch edge instead of the part's edge, so chamfers found no
  edges; fillets and chamfers that OpenCascade refused at meter scale are retried at millimeter scale.

## 0.1.0 (2026-10-01)

First public version: native Onshape feature trees from a description or a script, variables in a Variable
Studio, local test build, cost estimate before every push, paste export (0 calls), threads, STEP → editable tree.
