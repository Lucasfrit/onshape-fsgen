"""Sketch constraints written in the script (skConstraint, skPoint): checks, push JSON and paste (offline)."""
from pathlib import Path

import pytest

from fsgen.costmodel import fake_onshape
from fsgen.native import build as nb
from fsgen.native.paste import paste_export
from fsgen.native.script import trace

EXAMPLES = Path(__file__).resolve().parent.parent / "examples" / "native"
BRACKET = (EXAMPLES / "constrained_bracket.fs").read_text()
HDR = 'FeatureScript 3083;\nimport(path : "onshape/std/common.fs", version : "3083.0");\n'
ORIGIN = 'qCreatedBy(makeId("Origin"), EntityType.VERTEX)'


def sketch(code: str, extrude: bool = False) -> str:
    """A script with one Top sketch holding `code` (sk is the sketch)."""
    ex = ('extrude(context, id + "E", { "entities" : qSketchRegion(id + "S"), "endBound" : BoundingType.BLIND, '
          '"depth" : 5 * millimeter });') if extrude else ""
    return (HDR + "export function build(context is Context, id is Id)\n{\n"
            + '    variable(context, "w", 20 * millimeter);\n'
            + '    var sk = newSketch(context, id + "S", { "sketchPlane" : qCreatedBy(makeId("Top"), EntityType.FACE) });\n'
            + code + "\n    skSolve(sk);\n" + ex + "\n}\n")


def con(cid, ctype, first, second=None, **extra):
    m = [f'"constraintType" : ConstraintType.{ctype}', f'"localFirst" : "{first}"']
    if second == "origin":
        m.append(f'"externalSecond" : {ORIGIN}')
    elif second:
        m.append(f'"localSecond" : "{second}"')
    m += [f'"{k}" : {v}' for k, v in extra.items()]
    return f'    skConstraint(sk, "{cid}", {{ {", ".join(m)} }});\n'


LINE = '    skLineSegment(sk, "l1", { "start" : vector(0, 0) * millimeter, "end" : vector(20, 0) * millimeter });\n'
CIRCLE = '    skCircle(sk, "c1", { "center" : vector(10, 5) * millimeter, "radius" : 5 * millimeter });\n'


def constraints_of(src):
    tr = trace(src)
    assert tr.ok, tr.error
    sk = next(f for f in tr.features if f.sketch is not None)
    return sk, nb.feature_json(sk, {})["constraints"]


def test_bracket_is_fully_constrained_and_pushes_only_its_own_constraints():
    rec, cons = constraints_of(BRACKET)
    assert rec.sketch.dof == 0 and len(rec.sketch.constraints) == 20
    ids = [c["entityId"] for c in cons]
    assert ids == [c.cid for c in rec.sketch.constraints]  # no generated coincidences or origin dimensions
    by_id = {c["entityId"]: c for c in cons}
    expr = lambda cid: next(p["expression"] for p in by_id[cid]["parameters"] if "expression" in p)
    assert by_id["d1"]["constraintType"] == "LENGTH" and expr("d1") == "#width"
    assert expr("d6") == "#width - 20 mm"
    assert {p["parameterId"]: p.get("value") for p in by_id["d6"]["parameters"]}["direction"] == "HORIZONTAL"
    assert by_id["k7"]["parameters"][1]["parameterId"] == "externalSecond"


def test_bracket_push_and_repush_on_the_fake_server(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("ONSHAPE_ACCESS_KEY", "a")
    monkeypatch.setenv("ONSHAPE_SECRET_KEY", "b")
    monkeypatch.delenv("ONSHAPE_RUN_BUDGET", raising=False)
    from fsgen.onshape import Onshape
    from fsgen.usage import estimate_push
    tr = trace(BRACKET)
    with fake_onshape():
        o = Onshape()
        st = nb.get_studio(o, "T", "a" * 24, "b" * 24, fresh=True)
        assert estimate_push(tr, None, metrics=False).total == 6
        assert nb.push_trace(o, st, tr, log=lambda s: None).ok and o.calls == 6
    thicker = BRACKET.replace('"thickness", 10', '"thickness", 12')
    with fake_onshape():
        o = Onshape()
        assert nb.push_trace(o, st, trace(BRACKET), log=lambda s: None).ok and o.calls == 0
        est = estimate_push(trace(thicker), st, metrics=False).total
        assert nb.push_trace(o, st, trace(thicker), log=lambda s: None).ok
        assert o.calls == est == 2  # set variables + status check: the sketch is not re-sent


def test_paste_keeps_the_drawn_geometry():
    code, chk = paste_export(trace(BRACKET), "Bracket")
    assert chk["ok"], chk
    assert "skConstraint" not in code and "20 sketch constraints" in code


def test_unknown_ref_wrong_kind_and_mismatch_are_errors():
    tr = trace(sketch(LINE + con("d1", "LENGTH", "l2", length="20 * millimeter")))
    assert not tr.ok and 'no entity or point "l2"' in tr.error and "l1.end" in tr.error and tr.error_line
    tr = trace(sketch(LINE + con("d1", "RADIUS", "l1", length="20 * millimeter")))
    assert not tr.ok and "needs one circle or arc, got line" in tr.error
    tr = trace(sketch(LINE + con("d1", "LENGTH", "l1", length="#w + 1 * millimeter")))
    assert not tr.ok and "gives 20 mm but the constraint says 21 mm" in tr.error
    assert trace(sketch(LINE + con("d1", "LENGTH", "l1", length="#w"))).ok


@pytest.mark.parametrize("code, msg", [
    (con("s1", "SYMMETRIC", "l1"), "ConstraintType.SYMMETRIC is not supported yet"),
    (con("s1", "LENGTH", "l1", depth="1 * millimeter"), "unknown key(s) ['depth']"),
    (con("s1", "LENGTH", "l1"), '"length" must be a length'),
    (con("s1", "LENGTH", "l1", length="30 * degree"), '"length" must be a length'),
    (con("s1", "HORIZONTAL", "l1", length="1 * millimeter"), "takes no \"length\""),
    (con("s1", "LENGTH", "l1", direction="DimensionDirection.HORIZONTAL", length="#w"), "for ConstraintType.DISTANCE only"),
    (con("l1", "HORIZONTAL", "l1"), "already used by a sketch entity"),
    (con("h", "HORIZONTAL", "l1") + con("h", "HORIZONTAL", "l1"), "duplicate constraint id"),
    ('    skConstraint(sk, "o", { "constraintType" : ConstraintType.COINCIDENT, "localFirst" : "l1.start", '
     '"externalSecond" : qCreatedBy(makeId("Top"), EntityType.FACE) });\n', "supports only the sketch origin"),
])
def test_malformed_constraints(code, msg):
    tr = trace(sketch(LINE + code))
    assert not tr.ok and msg in tr.error, tr.error


@pytest.mark.parametrize("code, ok", [
    (con("t", "TANGENT", "l1", "c1"), True),  # circle (10, 5) r 5 touches the x axis
    (con("t", "TANGENT", "c1", "l1"), True),
    (con("k", "COINCIDENT", "l1.start", "origin"), True),
    (con("k", "COINCIDENT", "l1.end", "origin"), False),
    (con("k", "COINCIDENT", "c1.center", "l1"), False),
    (con("m", "MIDPOINT", "c1.center", "l1"), False),
    (con("v", "VERTICAL", "c1.center", "l1.start"), False),
    (con("h", "HORIZONTAL", "l1"), True),
    (con("h", "VERTICAL", "l1"), False),
    (con("d", "DISTANCE", "c1.center", "l1", length="5 * millimeter"), True),
    (con("d", "DISTANCE", "c1.center", "origin", direction="DimensionDirection.HORIZONTAL", length="10 * millimeter"), True),
    (con("d", "DISTANCE", "c1.center", "origin", direction="DimensionDirection.VERTICAL", length="10 * millimeter"), False),
    (con("d", "DISTANCE", "c1.center", "l1", direction="DimensionDirection.VERTICAL", length="5 * millimeter"), False),
    (con("d", "DIAMETER", "c1", length="10 * millimeter"), True),
    (con("d", "RADIUS", "c1", length="10 * millimeter"), False),
    (con("f", "FIX", "c1"), True),
])
def test_relations_and_dimensions_are_checked_against_the_geometry(code, ok):
    tr = trace(sketch(LINE + CIRCLE + code))
    assert tr.ok == ok, tr.error


def test_lines_circles_and_angles():
    lines = ('    skLineSegment(sk, "a", { "start" : vector(0, 0) * millimeter, "end" : vector(10, 0) * millimeter });\n'
             '    skLineSegment(sk, "b", { "start" : vector(0, 0) * millimeter, "end" : vector(0, 10) * millimeter });\n'
             '    skLineSegment(sk, "c", { "start" : vector(0, 5) * millimeter, "end" : vector(10, 5) * millimeter });\n'
             '    skLineSegment(sk, "d", { "start" : vector(0, 0) * millimeter, "end" : vector(10, 10) * millimeter });\n'
             '    skCircle(sk, "c1", { "center" : vector(30, 0) * millimeter, "radius" : 4 * millimeter });\n'
             '    skCircle(sk, "c2", { "center" : vector(30, 0) * millimeter, "radius" : 4 * millimeter });\n'
             '    skCircle(sk, "c3", { "center" : vector(40, 0) * millimeter, "radius" : 6 * millimeter });\n')
    good = [con("p", "PARALLEL", "a", "c"), con("q", "PERPENDICULAR", "a", "b"), con("e", "EQUAL", "a", "b"),
            con("g", "ANGLE", "a", "d", angle="45 * degree"), con("g2", "ANGLE", "d", "a", angle="135 * degree"),
            con("x", "CONCENTRIC", "c1", "c2"), con("y", "EQUAL", "c1", "c2"), con("t", "TANGENT", "c1", "c3"),
            con("z", "DISTANCE", "a", "c", length="5 * millimeter"), con("k", "COINCIDENT", "a.start", "b.start")]
    for g in good:
        assert trace(sketch(lines + g)).ok, (g, trace(sketch(lines + g)).error)
    bad = [con("p", "PARALLEL", "a", "b"), con("q", "PERPENDICULAR", "a", "d"), con("e", "EQUAL", "a", "d"),
           con("g", "ANGLE", "a", "d", angle="30 * degree"), con("x", "CONCENTRIC", "c1", "c3"),
           con("t", "TANGENT", "b", "c1"), con("e2", "EQUAL", "a", "c1"), con("z", "DISTANCE", "a", "d", length="5 * millimeter")]
    for b in bad:
        assert not trace(sketch(lines + b)).ok, b


def test_clockwise_arc_point_ids_follow_onshape():
    arc = ('    skArc(sk, "a1", { "start" : vector(0, 10) * millimeter, "mid" : vector(7.0710678118654755, 7.0710678118654755)'
           ' * millimeter, "end" : vector(10, 0) * millimeter });\n')
    rec, cons = constraints_of(sketch(arc + con("v", "VERTICAL", "a1.start", "a1.center")))
    # drawn clockwise: Onshape's arc runs counter-clockwise, so the script's start is Onshape's end
    assert rec.sketch.entities[0].geom["flipped"]
    params = {p["parameterId"]: p["value"] for p in cons[0]["parameters"]}
    assert params == {"localFirst": "a1.end", "localSecond": "a1.center"}


def test_rectangle_keeps_its_own_relations_and_points_are_sent():
    rect = ('    skRectangle(sk, "r", { "firstCorner" : vector(0, 0) * millimeter, "secondCorner" : vector(20, 10) * millimeter });\n'
            '    skPoint(sk, "p", { "position" : vector(5, 5) * millimeter });\n')
    src = sketch(rect + con("k", "COINCIDENT", "r.bottom.start", "origin")
                 + con("w", "LENGTH", "r.bottom", length="#w") + con("h", "DISTANCE", "r.left.start", "r.left.end",
                                                                    length="10 * millimeter"), extrude=True)
    rec, cons = constraints_of(src)
    assert rec.sketch.dof == 2  # the free point
    types = [c["constraintType"] for c in cons]
    assert types.count("COINCIDENT") == 5 and types.count("HORIZONTAL") == 2 and types.count("VERTICAL") == 2
    assert "DIAMETER" not in types and not any(c["entityId"].startswith(("pos", "vtx_", "dim")) for c in cons)
    j = nb.feature_json(rec, {})
    point = next(e for e in j["entities"] if e["entityId"] == "p")
    assert point["btType"] == "BTMSketchPoint-158" and abs(point["x"] - 0.005) < 1e-12
    tr = trace(src)
    free = trace(sketch(rect + con("k", "COINCIDENT", "p", "r.top"), extrude=True))
    assert not free.ok and "the drawn geometry gives 5 mm" in free.error
    code, chk = paste_export(tr, "Rect")
    assert chk["ok"] and abs(chk["paste_volume_mm3"] - 1000) < 1e-6


def test_degrees_of_freedom_report():
    from fsgen.native.constraints import describe
    rec, _ = constraints_of(sketch(LINE + con("h", "HORIZONTAL", "l1")))
    assert rec.sketch.dof == 3 and "3 degrees of freedom left" in describe(rec.sketch)
    rec, _ = constraints_of(sketch(LINE + con("h", "HORIZONTAL", "l1") + con("f", "FIX", "l1")))
    assert rec.sketch.dof == -1 and "1 more constraints than degrees of freedom" in describe(rec.sketch)


def test_sketches_without_constraints_are_unchanged():
    tr = trace((EXAMPLES / "plate.fs").read_text())
    cons = nb.feature_json(tr.features[0], {})["constraints"]
    assert any(c["entityId"].startswith("pos") or c["entityId"].startswith("dim") for c in cons)
