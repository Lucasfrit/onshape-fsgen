"""Tree JSON (`fsgen studio tree` / `from-tree`): a script as a feature tree another CAD program opens (offline)."""
import json
import math
from pathlib import Path

import pytest

from fsgen.native.local import build_local
from fsgen.native.script import trace
from fsgen.native.tree import FORMAT, TreeError, evaluate, from_tree, to_tree

ROOT = Path(__file__).resolve().parent.parent
EXAMPLES = ROOT / "examples" / "native"
GOLDEN = Path(__file__).resolve().parent / "trees"
ALL = sorted(p for p in EXAMPLES.rglob("*.fs"))


def volume(tr):
    loc = build_local(tr)
    assert loc.ok, loc.error
    return loc.metrics()["volume_mm3"]


@pytest.mark.parametrize("case", ["plate", "l_bracket", "constrained_bracket", "flange", "fit/lidded_box", "enclosure", "face_sketches",
                                  "generated/fan_adapter", "m12_bolt_nut"])
def test_golden_trees_are_current(case):
    """tests/trees/*.json are what Shapetree's File > Open is tested against. Regenerate after a deliberate change
    with `fsgen studio tree examples/native/<case>.fs --out tests/trees/<case>.json`."""
    stem = case.split("/")[-1]
    t = to_tree(trace((EXAMPLES / f"{case}.fs").read_text()), stem, f"{stem}.fs")
    golden = json.loads((GOLDEN / f"{stem}.json").read_text())
    t.pop("fsgenVersion"), golden.pop("fsgenVersion")
    assert t == golden


@pytest.mark.parametrize("path", ALL, ids=lambda p: p.stem)
def test_round_trip_builds_the_same_part(path):
    """Every example: script -> tree -> script builds what the original builds up to where the tree stopped, and
    every sketch comes back with constraints that its geometry satisfies."""
    src = path.read_text()
    tr = trace(src)
    t = to_tree(tr, path.stem)
    assert t["format"] == FORMAT
    back = trace(from_tree(json.loads(json.dumps(t))))
    assert back.ok, back.error
    tr.features = tr.features[:len(t["features"])]
    assert [f.name for f in back.features] == [f.name for f in tr.features]
    if any(f.feature_type == "extrude" for f in tr.features):
        assert volume(back) == pytest.approx(volume(tr), rel=1e-9, abs=1e-6)
    for f in back.features:
        if f.sketch is not None:
            assert f.sketch.constraints and f.sketch.dof is not None


def test_ai_sketches_get_fsgen_constraints_and_open_fully_constrained():
    t = json.loads((GOLDEN / "plate.json").read_text())
    sk = t["features"][0]
    assert sk["constraintsFrom"] == "fsgen" and sk["plane"] == "Top"
    assert {e["of"] for e in sk["entities"]} == {"outline"}
    dims = {c["type"]: c["value"] for c in sk["constraints"] if "value" in c}
    assert "#" in dims["DISTANCE"]["expression"]
    back = trace(from_tree(t))
    assert back.features[0].sketch.dof == 0
    assert t["stoppedAt"] is None
    mx, my = (f for f in t["features"] if f["type"] == "mirror")
    assert mx["features"] == ["Hole"] and my["features"] == ["Hole", "Mirror holes X"]
    assert mx["plane"]["normal"] == [1.0, 0.0, 0.0] and 'makeId("Right")' in mx["plane"]["query"]


def test_script_constraints_values_and_extrude_fields():
    t = json.loads((GOLDEN / "constrained_bracket.json").read_text())
    sk, ex = t["features"]
    assert sk["constraintsFrom"] == "script" and t["stoppedAt"] is None
    d6 = next(c for c in sk["constraints"] if c["id"] == "d6")
    assert d6 == {"id": "d6", "type": "DISTANCE", "first": "c1.center", "second": "origin", "direction": "HORIZONTAL",
                  "value": {"expression": "#width - 20 mm", "value": 40.0}}
    assert ex["regions"] == {"kind": "outer"} and ex["depth"] == {"expression": "#thickness", "value": 10.0}
    assert {v["name"]: v["value"] for v in t["variables"]}["holeDiameter"] == 6.0
    lb = json.loads((GOLDEN / "l_bracket.json").read_text())
    planes = {f["plane"] for f in lb["features"] if f["type"] == "sketch"}
    assert "Front" in planes or "Right" in planes
    assert any(f.get("scope") for f in lb["features"] if f["type"] == "extrude")
    assert any(f.get("symmetric") or f.get("secondDirection") for f in lb["features"] if f["type"] == "extrude")


def test_picked_regions_and_arcs_round_trip():
    src = (EXAMPLES / "constrained_bracket.fs").read_text().replace(
        '"entities" : qSketchRegion(id + "Profile", true),',
        '"entities" : qContainsPoint(qSketchRegion(id + "Profile"), vector(30, 2, 0) * millimeter),')
    t = to_tree(trace(src), "x")
    assert t["features"][1]["regions"] == {"kind": "points", "points": [[30.0, 2.0, 0.0]]}
    assert volume(trace(from_tree(t))) == pytest.approx(volume(trace(src)))
    hdr = 'FeatureScript 3083;\nimport(path : "onshape/std/common.fs", version : "3083.0");\n'
    arc = hdr + '''export function build(context is Context, id is Id) {
        var sk = newSketch(context, id + "S", { "sketchPlane" : qCreatedBy(makeId("Front"), EntityType.FACE) });
        skArc(sk, "a", { "start" : vector(0, 10) * millimeter, "mid" : vector(7.0710678118654755, 7.0710678118654755) * millimeter, "end" : vector(10, 0) * millimeter });
        skLineSegment(sk, "l", { "start" : vector(10, 0) * millimeter, "end" : vector(0, 0) * millimeter });
        skLineSegment(sk, "m", { "start" : vector(0, 0) * millimeter, "end" : vector(0, 10) * millimeter });
        skSolve(sk);
        extrude(context, id + "E", { "entities" : qSketchRegion(id + "S"), "endBound" : BoundingType.BLIND, "depth" : 4 * millimeter });
    }'''
    t = to_tree(trace(arc), "arc")
    a = t["features"][0]["entities"][0]
    assert a["kind"] == "arc" and a["start"] == [0.0, 10.0] and a["radius"] == 10.0
    assert volume(trace(from_tree(t))) == pytest.approx(math.pi * 100 / 4 * 4)


def test_expressions_and_errors():
    assert evaluate("#w / 2 + 5 mm", {"w": 0.06}) == pytest.approx(0.035)
    assert evaluate("2 ^ 3 * 1 mm - abs(-1 mm)", {}) == pytest.approx(0.007)
    assert evaluate("sin(30 deg)", {}) == pytest.approx(0.5)
    with pytest.raises(TreeError, match="unknown variable"):
        evaluate("#nope", {})
    with pytest.raises(TreeError, match="unsupported"):
        evaluate("__import__('os')", {})
    with pytest.raises(TreeError, match="not an fsgen-tree/1"):
        from_tree({"format": "other"})
    with pytest.raises(TreeError, match="Variable Studio"):
        to_tree(trace((EXAMPLES / "plate.fs").read_text(), "tree"), "x")


def test_fillets_carry_their_query_and_edge_picks():
    t = json.loads((GOLDEN / "l_bracket.json").read_text())
    assert t["stoppedAt"] is None
    fillet = next(f for f in t["features"] if f["type"] == "fillet")
    assert fillet["edges"]["query"].startswith("q") and 'id + "' in fillet["edges"]["query"]
    assert fillet["edges"]["picks"] and all(len(p["point"]) == 3 and p["curve"] for p in fillet["edges"]["picks"])
    assert fillet["radius"]["value"] > 0


def test_revolve_axis_is_a_sketch_line_and_a_world_line():
    t = json.loads((GOLDEN / "flange.json").read_text())
    rev = next(f for f in t["features"] if f["type"] == "revolve")
    assert rev["axis"]["sketchLine"] == {"sketch": "Profile sketch", "entity": "axis"}
    assert rev["axis"]["line"] == {"origin": [0.0, 0.0, 0.0], "direction": [0.0, 0.0, 1.0]}
    assert rev["full"] and rev["angle"] is None
    assert t["stoppedAt"] is None
    pat = next(f for f in t["features"] if f["type"] == "circularPattern")
    assert pat["axis"]["line"]["direction"] == [0.0, 0.0, 1.0] and pat["count"]["expression"].startswith("#")


def test_chamfer_and_partial_revolve_round_trip():
    hdr = 'FeatureScript 3083;\nimport(path : "onshape/std/common.fs", version : "3083.0");\n'
    src = hdr + """export function build(context is Context, id is Id) {
        variable(context, "w", 2 * millimeter);
        var sk = newSketch(context, id + "S", { "sketchPlane" : qCreatedBy(makeId("Front"), EntityType.FACE) });
        skRectangle(sk, "r", { "firstCorner" : vector(10, 0) * millimeter, "secondCorner" : vector(20, 10) * millimeter });
        skLineSegment(sk, "axis", { "start" : vector(0, 0) * millimeter, "end" : vector(0, 10) * millimeter, "construction" : true });
        skSolve(sk);
        revolve(context, id + "R", { "entities" : qSketchRegion(id + "S"), "axis" : sketchEntityQuery(id + "S", EntityType.EDGE, "axis"),
                "fullRevolve" : false, "angle" : 90 * degree });
        chamfer(context, id + "C", { "entities" : qCreatedBy(id + "R", EntityType.EDGE), "chamferType" : ChamferType.EQUAL_OFFSETS, "width" : #w / 4 });
    }"""
    tr = trace(src)
    assert tr.ok, tr.error
    t = to_tree(tr, "x")
    assert t["stoppedAt"] is None
    rev, ch = t["features"][1:]
    assert rev["angle"] == {"expression": "90 deg", "value": 90.0} and not rev["full"]
    assert ch["type"] == "chamfer" and ch["width"]["value"] == 0.5 and len(ch["edges"]["picks"]) >= 8
    assert volume(trace(from_tree(t))) == pytest.approx(volume(tr))


def test_offset_planes_and_sketches_on_them():
    t = json.loads((GOLDEN / "lidded_box.json").read_text())
    planes = [f for f in t["features"] if f["type"] == "plane"]
    assert planes and planes[0]["base"] in ("Top", "Front", "Right") and planes[0]["offset"]["value"] > 0
    assert any(f["type"] == "sketch" and f["plane"] == planes[0]["name"] for f in t["features"])


def test_linear_pattern_round_trips():
    src = (EXAMPLES / "plate.fs").read_text().replace('''    mirror(context, id + "Mirror holes X", {
        "patternType" : PatternType.FEATURE,
        "instanceFunction" : [id + "Hole"],
        "mirrorPlane" : qCreatedBy(makeId("Right"), EntityType.FACE) });''', '''    linearPattern(context, id + "Mirror holes X", {
        "patternType" : PatternType.FEATURE,
        "instanceFunction" : [id + "Hole"],
        "directionOne" : qCreatedBy(makeId("Right"), EntityType.FACE),
        "distance" : #width - 2 * #holeInset, "instanceCount" : 2 });''')
    tr = trace(src)
    assert tr.ok, tr.error
    t = to_tree(tr, "x")
    assert t["stoppedAt"] is None
    lp = next(f for f in t["features"] if f["type"] == "linearPattern")
    assert lp["direction"]["vector"] == [1.0, 0.0, 0.0] and lp["distance"]["value"] == 64.0 and lp["count"]["value"] == 2
    assert volume(trace(from_tree(t))) == pytest.approx(volume(trace(src)))


def test_shell_and_face_sketches():
    t = json.loads((GOLDEN / "enclosure.json").read_text())
    sh = next(f for f in t["features"] if f["type"] == "shell")
    assert sh["faces"]["picks"] == [{"point": sh["faces"]["picks"][0]["point"], "surface": "plane"}]
    assert sh["faces"]["picks"][0]["point"][2] == 30.0 and sh["thickness"]["expression"] == "#wall"
    t = json.loads((GOLDEN / "face_sketches.json").read_text())
    faces = [f for f in t["features"] if f["type"] == "sketch" and f["plane"] == "face"]
    assert len(faces) == 3
    top = faces[0]["face"]
    assert top["x"] == [1.0, 0.0, 0.0] and top["y"] == [0.0, 1.0, 0.0] and top["normal"] == [0.0, 0.0, 1.0]
    assert top["origin"][:2] == [0.0, 0.0] and len(top["point"]) == 3 and "qCapEntity" in top["query"]
    # dimensioned from the projected origin, so the face sketch is driven by the variables like the others
    assert any(c.get("second") == "origin" for c in faces[0]["constraints"])


def test_every_example_comes_out_whole():
    for path in ALL:
        t = to_tree(trace(path.read_text()), path.stem)
        assert t["stoppedAt"] is None, (path.stem, t["stoppedAt"])


def test_loft_helix_and_sweep():
    t = json.loads((GOLDEN / "fan_adapter.json").read_text())
    loft = next(f for f in t["features"] if f["type"] == "loft")
    assert [p["regions"] for p in loft["profiles"]] == [{"kind": "all"}, {"kind": "all"}] and loft["scope"]
    t = json.loads((GOLDEN / "m12_bolt_nut.json").read_text())
    helix = next(f for f in t["features"] if f["type"] == "helix")
    assert helix["axisType"] == "CIRCLE" and helix["reference"]["sketchEntity"]["entity"] == "helixCircle"
    assert helix["world"]["clockwise"] and helix["world"]["pitch"] == helix["helicalPitch"]["value"]
    sweep = next(f for f in t["features"] if f["type"] == "sweep")
    assert sweep["path"]["feature"] == helix["name"] and sweep["operation"] == "ADD"


def test_out_dash_writes_only_the_json_to_stdout(tmp_path, monkeypatch, capsys):
    import sys
    from fsgen.cli import main
    monkeypatch.chdir(tmp_path)
    for action, fmt in (("tree", FORMAT), ("bundle", "fsgen-feature-bundle/1")):
        sys.argv = ["fsgen", "studio", action, str(EXAMPLES / "plate.fs"), "--out", "-"]
        with pytest.raises(SystemExit) as done:
            main()
        assert done.value.code in (0, None)
        out, err = capsys.readouterr()
        assert json.loads(out)["format"] == fmt and "wrote stdout" in err
    assert not (tmp_path / "out").exists()
