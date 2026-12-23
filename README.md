# onshape-fsgen

**Describe a part in words and get a real Onshape part: sketches, extrudes and fillets in the feature tree,
exactly as if you had modelled it yourself, and every one of them editable afterwards.**

![License: MIT](https://img.shields.io/badge/license-MIT-blue) ![Python 3.11–3.14](https://img.shields.io/badge/python-3.11%E2%80%933.14-blue) ![Status: experimental](https://img.shields.io/badge/status-experimental-orange) ![Onshape](https://img.shields.io/badge/CAD-Onshape-0b6fcf)

<p align="center">
  <img src="docs/images/fan_adapter_build.gif" width="760" alt="Fan adapter in Onshape, stepped through its feature tree with the rollback bar">
</p>
<p align="center"><em>A fan adapter generated from a short written description, shown in Onshape by moving the
rollback bar down its feature tree. Nothing is imported geometry; fsgen created every variable, sketch and
feature through the Onshape API.</em></p>

**See for yourself:** the example parts are in a [public Onshape document](https://cad.onshape.com/documents/1fb090da32717a692a4130a3/w/dd197b61b6df7a8ada3240df/e/1bf2dc907f8a5ed598df9b97): open it with any Onshape
account, copy it, and change a variable or a sketch. The descriptions the generated parts were made from are
in [examples/prompts.md](examples/prompts.md).

This repository holds two things that work together:

- **fsgen**, a command-line tool that runs on your computer: an AI (or you) writes the part as a short script,
  fsgen builds and checks it locally, and delivers it to Onshape.
- **[fsgen Feature Tree Import](onshape-app/README.md)**, an Onshape app: a panel in the Part Studio that takes the
  part file fsgen makes and adds the part as a normal feature tree. It is working in private testing and not in
  the App Store yet.

<p align="center"><img src="docs/images/onshape_app.png" width="760" alt="The app's panel in an Onshape Part Studio after adding a mounting plate: seven features ticked off, and the same seven features in the feature tree"><br>
<em>The app after adding the sample plate: seven editable features, and a volume that matches the local build.</em></p>

## What makes it different

LLM-generated 3D models are easy to find, but they arrive as a mesh, a STEP file or one opaque block of code:
geometry you can look at but not really edit. fsgen builds the part **the way a person would in Onshape**:

- **Variables** for every key dimension, either in a Variable Studio (default, shown below) or at the top of the
  tree (`#slotLength = 40 mm`, `#boltCount = 6`), edited like any Onshape variable.
- **Sketches with constraints and dimensions**, driven by those variables: rectangles, circles, slots and
  profiles are dimensioned with live expressions such as `#width / 2 - #holeInset`. Change a variable and the
  sketch, and everything built on it, updates.
- **Standard features**: Extrude (new / add / remove), Revolve, Loft, Sweep along a helix (threads), Fillet,
  Chamfer, Shell, Plane, Linear / Circular / Mirror patterns, Boolean… with readable names ("Base plate",
  "Vent slot pattern", "Inside fillet").
- **Edit anything afterwards** in Onshape, by hand, or by changing the script and pushing again; fsgen then
  updates only the features that changed.

All 98 Onshape standard features can be used; parameters are checked against Onshape's own feature
definitions before anything is sent.

<p align="center"><img src="docs/images/variable_studio.png" width="460" alt="Variable Studio with the pillow block's variables"><br>
<em>The pillow block's variables in its Variable Studio: change a value and the part updates.</em></p>

<details>
<summary><b>More parts built with fsgen</b> (pillow block, NEMA 17 motor mount, enclosure, flange)</summary>
<br>
<p align="center">
  <img src="docs/images/tree_pillow_block.png" width="380" alt="Pillow block feature tree">
  <img src="docs/images/tree_nema17_mount.png" width="380" alt="NEMA 17 motor mount feature tree">
</p>
<p align="center">
  <img src="docs/images/tree_enclosure.png" width="380" alt="Enclosure feature tree">
  <img src="docs/images/tree_flange.png" width="380" alt="Flange feature tree">
</p>
<p align="center"><em>Pillow block, generated from a description (9 features, variables in a Variable Studio) ·
NEMA 17 mount, generated from a description (23 features including its 12 variables;
slots, mirrored screw holes, inside fillet) · enclosure (shell, rounded corners, bosses on an offset plane, cable
hole) and flange (revolve, bolt-hole circular pattern, chamfer): hand-written reference scripts that serve as the
AI's examples, built in Onshape by fsgen</em></p>
</details>

## How it works

```
"60 x 40 mm plate with four M4 holes and rounded corners"
        │
        ▼  an AI (Claude by default, or another LLM) writes a Part Studio script:
        │  FeatureScript calling Onshape's standard features + #variables
        │
        ▼  checked and test-built on your computer first (no API calls)
        │
        ▼  sent to Onshape feature by feature (by fsgen, or by the app)  ──►  an editable feature tree in a new Part Studio
```

The local test build is a supporting tool, not the point: an OpenCascade engine that reproduces Onshape's
feature behaviour, so mistakes are caught and fixed before they cost API calls, and the result can be checked
(sizes, holes, volume, a preview image). Onshape's education plans allow 2,500 API calls per year, so fsgen
shows the cost before each push (the example parts: 11–19 calls each) and re-sends only what changed.

If you don't need to edit the sketches later, there is a **0-call alternative**: the same part as one
parametric custom feature that you paste into a Feature Studio and adjust through its parameter dialog.

### Example: a 3D-printable screwdriver with threads

<p align="center"><img src="docs/images/neo_screwdriver.png" width="420" alt="3D-printable screwdriver: handle, collet nut and end cap"></p>

A handle for the NEO Tools 04-227 precision bits, designed in a chat with the product's dimensions looked up
online: three parts laid out for printing, an M12 × 2 thread with a collet nut that clamps the bit, and a
snap-on end cap (local preview; the fit of the thread was checked locally). Script:
[examples/native/generated/neo_screwdriver.fs](examples/native/generated/neo_screwdriver.fs).

### How is this different from the Onshape MCP servers?

Onshape's [FeatureScript MCP server](https://www.onshape.com/en/blog/get-started-featurescript-mcp-server)
has an AI write custom features, typically tools with their own dialog that work on geometry you select.
fsgen's paste option also produces a custom feature, but one that builds a whole part from its parameters
(lengths, angles, counts), checked locally and with no API calls. Its main output, a native feature tree, is
something the MCP server doesn't make. Community MCP servers (e.g.
[onshape-mcp](https://github.com/hedless/onshape-mcp)) do create native features, one tool call at a time,
checking each one in Onshape, so every attempt and correction costs API calls. fsgen writes the whole part
first, checks and builds it locally, and then pushes it with a known number of calls. The limit of this
approach: features the local builder can't build yet are only checked against Onshape's feature definitions
offline; their geometry is checked in Onshape after the push (see [What it can build today](#what-it-can-build-today)).

## Quick start

Requirements: Python 3.11–3.14. To have parts designed for you, also an AI (see [Which AI?](#which-ai); Claude works
out of the box). Onshape API keys (*My Account → Developer → API keys*) are only needed to push a native tree with
fsgen; everything else below works without them.

```bash
git clone https://github.com/Lucasfrit/onshape-fsgen && cd onshape-fsgen
python3 -m venv .venv && .venv/bin/pip install -e . pytest
.venv/bin/fsgen studio build examples/native/plate.fs   # try it: builds an example, no AI and no Onshape
```

That writes a STEP, an STL and a preview image to `out/plate/`. `.venv/bin/pytest` runs the test suite, also offline
(about three minutes). To push to Onshape, `cp .env.example .env` and fill in your API keys.

**In a chat with your coding assistant** (you steer between iterations). In Claude Code:

```
/make-part a 60 x 40 x 5 mm mounting plate with four 4.5 mm holes 6 mm from the corners and 3 mm corner fillets
```

Other assistants (Codex, Cursor, Copilot, Gemini CLI, …) read the same workflow from
[AGENTS.md](AGENTS.md): ask them to "make a part: …" in this folder.

**Or with one command:**

```bash
.venv/bin/fsgen generate "…description…" --paste --name "My part"      # 0 API calls → paste_feature.fs
.venv/bin/fsgen generate "…description…" --name "My part" --budget 40  # native feature tree in Onshape
```

To paste: create a Feature Studio in Onshape, paste the file, and insert the feature in a Part Studio.

For the Onshape app, make a part file from the script (`parts/<name>.fs`, or `part_studio.fs` in the run's output
folder) and choose it in the panel:

```bash
.venv/bin/fsgen studio bundle examples/native/plate.fs --name "Plate"  # 0 API calls → out/bundle/plate.json
```

## Which AI?

fsgen is not tied to one model: the AI only has to write a text file (the Part Studio script); checking,
building and talking to Onshape is done by fsgen.

| how you work | AI | setup |
|---|---|---|
| chat with a coding assistant | Claude Code (`/make-part`), Codex, Cursor, Copilot, Gemini CLI, … | none: they follow [AGENTS.md](AGENTS.md) and run `fsgen spec` / `fsgen studio build` / `paste` / `push` |
| one command, `fsgen generate` | Claude (default) | logged-in `claude` CLI, or `ANTHROPIC_API_KEY` |
| one command, `fsgen generate` | any LLM with a command-line tool: local models via Ollama, Gemini CLI, `llm`, … | `FSGEN_LLM_COMMAND="ollama run qwen2.5-coder:32b"` (prompt on stdin, answer on stdout) |
| by hand | you | write the script yourself; `fsgen studio build` checks it |

So far it has been used and tested with Claude; other models should work through the same interface, but how
well they write FeatureScript is untested. Results improve with models that can read the preview image and
search the web.

## Three ways into Onshape

| | **Push** a native tree | **Import** with the app | **Paste** a custom feature |
|---|---|---|---|
| Command | `fsgen studio push` | `fsgen studio bundle`, then the panel | `fsgen studio paste` |
| Needs | API keys | the app (private testing for now) | nothing |
| API calls | ≈ features + 5 (a 9-feature part: 14) | about the same; they stop counting against your allocation [once the app is public](onshape-app/README.md) | 0 |
| In Onshape | separate Sketch / Extrude / Fillet / … features | the same native tree | one feature with a parameter dialog |
| Later edits | edit any sketch, dimension or feature; re-push costs 1–2 calls | edit any sketch, dimension or feature | change parameters in the dialog |
| Checked first | locally, then a volume check in Onshape | locally, then a volume check in Onshape | locally |

Push goes to an `fsgen-workspace` document, or to your own with `--document <Onshape URL>`. If you only want to
look at a part, importing a STEP costs fewer calls; the native tree pays off once you edit or iterate
(variables drive the sketch dimensions, so changing one in the Variable Studio costs nothing).

## What it can build today

Sketches (lines, arcs, circles, rectangles, polylines, polygons) on default planes, offset planes or part faces · extrude
(new / add / remove / intersect, blind, through-all, symmetric, two directions) · revolve · loft · fillet ·
chamfer · shell · booleans · linear / circular / mirror feature patterns (including patterns of patterns) ·
helix + sweep (threads). Not yet: draft, sheet metal, surfaces. Full table:
[docs/CAPABILITIES.md](docs/CAPABILITIES.md).

Also: **STEP → editable tree** (`fsgen recognize part.step`) using
[featuretree](https://github.com/punkfab/featuretree)'s feature recognition, for prismatic parts.

## Main commands

| command | what it does | Onshape calls |
|---|---|---|
| `fsgen generate "…" [--paste] [--llm-command "…"]` | prompt → script → local build/review → paste file or native tree | 0 / ≈ features + 5 |
| `fsgen studio build file.fs` | local build: STEP, STL, preview, print check, cost estimate | 0 |
| `fsgen studio fit file.fs` | parts in their assembled position: overlaps, hinge/slide motions, snap fits | 0 |
| `fsgen studio view file.fs` | interactive 3D viewer (HTML): print layout and assembly | 0 |
| `fsgen studio paste file.fs` | custom feature to paste (clipboard) | 0 |
| `fsgen studio bundle file.fs` | part file for the Onshape app | 0 |
| `fsgen studio tree file.fs` / `from-tree file.json` | the feature tree as JSON for another CAD program, and back | 0 |
| `fsgen studio push file.fs [--document URL]` | create / update the native tree incrementally | as estimated |
| `fsgen recognize part.step` | STEP → editable Part Studio script | 0 |
| `fsgen features [type]` | feature catalog / one feature's parameters | 0 |
| `fsgen usage` | API calls used and left | 0 |

All commands and options: [docs/REFERENCE.md](docs/REFERENCE.md).

## What's new

- An Onshape app that adds a part as a native feature tree from a part file (`studio bundle`).
- Scripts can write their own sketch constraints and dimensions, checked against the drawn geometry.
- The feature tree as documented JSON (`studio tree`, `studio from-tree`) for other CAD programs.
- Sketches on part faces, driven by variables like sketches on planes.
- Variables now move every sketch line, polyline and arc point, not only rectangles and circles.
- `--document <Onshape URL>`: build in your own document.
- Multi-part designs: fit check (`studio fit`), 3D viewer (`studio view`) and a print check, all offline.

Full list: [CHANGELOG.md](CHANGELOG.md).

## Documentation

- [docs/CAPABILITIES.md](docs/CAPABILITIES.md): what runs locally vs. in Onshape, feature table, local builder.
- [docs/FINDINGS.md](docs/FINDINGS.md): Onshape API and FeatureScript behaviours discovered along the way
  (undocumented quirks, call accounting, what costs what). Useful even if you don't use fsgen.
- [onshape-app/README.md](onshape-app/README.md): the Onshape app: how it works, trying it without an Onshape account.
- [docs/REFERENCE.md](docs/REFERENCE.md): commands, file formats, the script dialect, rules, adding features.
- [rules.md](rules.md): the modelling rules the LLM follows (edit to taste).
- [CHANGELOG.md](CHANGELOG.md): what changed in each version.

## Status and limitations

Experimental: built and tested by one person over a few sessions, with help from Claude Code. Dimensions
the description doesn't give are assumed (and listed in `assumptions.md`) or looked up on the web, and
dimensions that contradict each other may be changed (see the fan adapter in
[examples/prompts.md](examples/prompts.md)). How many repair rounds a part needs depends on the model: complex
parts need a strong one and more tokens. Several advanced features are not supported yet. Threads build
locally, but some helix/sweep details are not yet confirmed in Onshape. The app has added the sample plate in Onshape
(twice, volume matching); parts with sketches on part faces are so far only tested against a fake Onshape.
Not affiliated with Onshape or PTC.

## Credits and license

- STEP feature recognition: [featuretree](https://github.com/punkfab/featuretree) (MIT), vendored in
  `third_party/featuretree` with its license.
- Geometry: [build123d](https://github.com/gumyr/build123d) / OpenCascade (OCP).
- Onshape behaviours were measured with the public Onshape REST API and FeatureScript documentation.

MIT License, see [LICENSE](LICENSE).
