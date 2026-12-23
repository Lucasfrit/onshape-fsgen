"""Sketch constraints and dimensions written in a Part Studio script (`skConstraint`).

A script may constrain its own sketches with standard FeatureScript calls, for example a sketch exported from
another CAD program that already holds the designer's relations and dimensions:

    skPoint(sk, "p1", { "position" : vector(10, 5) * millimeter });
    skConstraint(sk, "k1", { "constraintType" : ConstraintType.COINCIDENT, "localFirst" : "l1.end", "localSecond" : "l2.start" });
    skConstraint(sk, "d1", { "constraintType" : ConstraintType.DISTANCE, "localFirst" : "l1.start", "localSecond" : "l1.end",
                             "direction" : DimensionDirection.HORIZONTAL, "length" : #width });

The geometry in the script is already where the constraints put it: fsgen does not solve sketches. The tracer
checks every constraint against the drawn geometry (so the local build is what Onshape will solve to), and the
push sends them as the sketch's constraints instead of the ones fsgen would generate. See docs/REFERENCE.md.
"""
from __future__ import annotations

import math
import re
from dataclasses import dataclass, field

import numpy as np

from ..fslite.values import EnumVal, FSError, Q, Vec, dims_of, fmt, mag

ORIGIN_TEXT = 'qCreatedBy(makeId("Origin"), EntityType.VERTEX)'
ORIGIN = "<origin>"
LENGTH_TOL = 1e-6  # m (0.001 mm)
ANGLE_TOL = 1e-5  # rad

# Onshape's ConstraintType members (so a script naming one fsgen cannot write yet gets a clear message)
CONSTRAINT_TYPES = ["NONE", "COINCIDENT", "PARALLEL", "VERTICAL", "HORIZONTAL", "PERPENDICULAR", "CONCENTRIC",
                    "MIDPOINT", "TANGENT", "EQUAL", "LENGTH", "DISTANCE", "ANGLE", "RADIUS", "NORMAL", "FIX",
                    "PROJECTED", "OFFSET", "CIRCULAR_PATTERN", "PIERCE", "LINEAR_PATTERN", "MAJOR_DIAMETER",
                    "MINOR_DIAMETER", "QUADRANT", "DIAMETER", "SILHOUETTED", "CENTERLINE_DIMENSION", "INTERSECTED",
                    "RHO", "EQUAL_CURVATURE", "BEZIER_DEGREE", "FREEZE", "SYMMETRIC"]
DIMENSION_DIRECTIONS = ["MINIMUM", "HORIZONTAL", "VERTICAL"]
SUPPORTED = ["COINCIDENT", "HORIZONTAL", "VERTICAL", "PARALLEL", "PERPENDICULAR", "TANGENT", "EQUAL", "CONCENTRIC",
             "MIDPOINT", "FIX", "DISTANCE", "LENGTH", "RADIUS", "DIAMETER", "ANGLE"]
DIMENSIONS = {"DISTANCE": "length", "LENGTH": "length", "RADIUS": "length", "DIAMETER": "length", "ANGLE": "angle"}
KEYS = {"constraintType", "localFirst", "localSecond", "externalSecond", "length", "angle", "direction"}
ENTITY_DOF = {"point": 2, "line": 4, "circle": 3, "arc": 5}


@dataclass
class ConstraintRec:
    cid: str
    ctype: str
    first: str
    second: str | None = None  # a local ref, ORIGIN, or None
    value: object = None  # Q for dimensions
    direction: str = "MINIMUM"
    line: int = 0
    removes: int = 0  # degrees of freedom this constraint removes (estimate)


@dataclass
class Ref:
    kind: str  # point | line | circle | arc
    p: np.ndarray | None = None  # point
    p0: np.ndarray | None = None  # line/arc start (as written in the script)
    p1: np.ndarray | None = None
    c: np.ndarray | None = None  # circle/arc center
    r: float = 0.0


@dataclass
class SketchRefs:
    refs: dict[str, Ref] = field(default_factory=dict)
    owner: dict[str, str] = field(default_factory=dict)  # point id -> entity it belongs to


def sketch_refs(sk) -> SketchRefs:
    """Every id a constraint may name in sketch `sk`: entities, their end/center points, free points."""
    out = SketchRefs()
    for e in sk.entities:
        g = e.geom
        if e.kind == "point":
            out.refs[e.name] = Ref("point", p=np.asarray(g["p"].a, float))
        elif e.kind == "line":
            p0, p1 = np.asarray(g["p0"].a, float), np.asarray(g["p1"].a, float)
            out.refs[e.name] = Ref("line", p0=p0, p1=p1)
            for k, p in (("start", p0), ("end", p1)):
                out.refs[f"{e.name}.{k}"] = Ref("point", p=p)
                out.owner[f"{e.name}.{k}"] = e.name
        elif e.kind == "circle":
            c = np.asarray(g["c"].a, float)
            out.refs[e.name] = Ref("circle", c=c, r=float(mag(g["r"])))
            out.refs[f"{e.name}.center"] = Ref("point", p=c)
            out.owner[f"{e.name}.center"] = e.name
        elif e.kind == "arc":
            c = np.array([g["cx"], g["cy"]], float)
            p0, p1 = np.asarray(g["p0"].a, float), np.asarray(g["p1"].a, float)
            out.refs[e.name] = Ref("arc", c=c, r=float(g["r"]), p0=p0, p1=p1)
            for k, p in (("start", p0), ("end", p1), ("center", c)):
                out.refs[f"{e.name}.{k}"] = Ref("point", p=p)
                out.owner[f"{e.name}.{k}"] = e.name
    return out


def parse(sk, cid, m, line: int = 0) -> ConstraintRec:
    """Validate the skConstraint call's map (not the geometry yet) and return its record."""
    where = f"skConstraint \"{cid}\""
    if not isinstance(cid, str) or not re.fullmatch(r"[A-Za-z0-9_]+", cid):
        raise FSError("skConstraint: constraint id must be a string of letters, digits and _ like \"d1\"")
    if any(c.cid == cid for c in sk.constraints):
        raise FSError(f"{where}: duplicate constraint id")
    if any(e.name == cid for e in sk.entities):
        raise FSError(f"{where}: the id is already used by a sketch entity")
    if not isinstance(m, dict):
        raise FSError(f"{where}: third argument must be a map")
    unknown = set(m) - KEYS
    if unknown:
        raise FSError(f"{where}: unknown key(s) {sorted(unknown)}; fsgen supports {sorted(KEYS)}")
    ct = m.get("constraintType")
    if not isinstance(ct, EnumVal) or ct.enum != "ConstraintType":
        raise FSError(f"{where}: \"constraintType\" must be ConstraintType.X, e.g. ConstraintType.COINCIDENT")
    if ct.name not in SUPPORTED:
        raise FSError(f"{where}: ConstraintType.{ct.name} is not supported yet; supported: {', '.join(SUPPORTED)}")
    first = m.get("localFirst")
    if not isinstance(first, str):
        raise FSError(f"{where}: \"localFirst\" must be a sketch entity or point id like \"l1\" or \"l1.end\"")
    second = m.get("localSecond")
    if second is not None and not isinstance(second, str):
        raise FSError(f"{where}: \"localSecond\" must be a sketch entity or point id")
    if "externalSecond" in m:
        if second is not None:
            raise FSError(f"{where}: give \"localSecond\" or \"externalSecond\", not both")
        ext = m["externalSecond"]
        if getattr(ext, "text", None) != ORIGIN_TEXT:
            raise FSError(f"{where}: \"externalSecond\" supports only the sketch origin, {ORIGIN_TEXT}")
        second = ORIGIN
    rec = ConstraintRec(cid, ct.name, first, second, line=line)
    key = DIMENSIONS.get(ct.name)
    other = ({"length", "angle"} - {key}) if key else {"length", "angle"}
    for k in other:
        if k in m:
            raise FSError(f"{where}: ConstraintType.{ct.name} takes no \"{k}\"")
    if key:
        v = m.get(key)
        want = (1, 0) if key == "length" else (0, 1)
        if v is None or isinstance(v, bool) or not isinstance(v, (Q, int, float)) or dims_of(v) != want:
            raise FSError(f"{where}: \"{key}\" must be {'a length' if key == 'length' else 'an angle'}, got {fmt(v)}")
        if mag(v) <= 0:
            raise FSError(f"{where}: \"{key}\" must be positive, got {fmt(v)} (use COINCIDENT for zero distances)")
        rec.value = v
    if "direction" in m:
        d = m["direction"]
        if ct.name != "DISTANCE":
            raise FSError(f"{where}: \"direction\" is for ConstraintType.DISTANCE only")
        if not isinstance(d, EnumVal) or d.enum != "DimensionDirection" or d.name not in DIMENSION_DIRECTIONS:
            raise FSError(f"{where}: \"direction\" must be DimensionDirection.MINIMUM, HORIZONTAL or VERTICAL")
        rec.direction = d.name
    return rec


# ------------------------------------------------------------------ geometry checks
def _dist_point_line(p, a, b) -> float:
    d = b - a
    return abs(float(d[0] * (p[1] - a[1]) - d[1] * (p[0] - a[0]))) / float(np.linalg.norm(d))


def _unit(a, b):
    d = b - a
    return d / np.linalg.norm(d)


def check(sk, c: ConstraintRec, refs: SketchRefs) -> None:
    """Raise FSError if constraint `c` names unknown or wrong kinds of refs, or the geometry does not satisfy it."""
    where = f"skConstraint \"{c.cid}\" (ConstraintType.{c.ctype})"
    origin = Ref("point", p=np.zeros(2))

    def get(name):
        if name == ORIGIN:
            return origin
        r = refs.refs.get(name)
        if r is None:
            known = ", ".join(sorted(refs.refs))[:600]
            raise FSError(f"{where}: sketch \"{sk.name}\" has no entity or point \"{name}\". Known: {known}")
        return r

    a = get(c.first)
    b = get(c.second) if c.second is not None else None
    ka, kb = a.kind, (b.kind if b is not None else None)
    curve = ("circle", "arc")
    tl, ta = LENGTH_TOL, ANGLE_TOL

    def bad(msg):
        raise FSError(f"{where}: {msg}")

    def needs(ok, what):
        if not ok:
            bad(f"needs {what}, got {ka}" + (f" and {kb}" if kb else ""))

    def want(actual, expected, unit="mm"):
        scale = 1000 if unit == "mm" else 180 / math.pi
        tol = tl if unit == "mm" else ta
        if abs(actual - expected) > tol:
            bad(f"the drawn geometry gives {actual * scale:.6g} {unit} but the constraint says "
                f"{expected * scale:.6g} {unit}; fix the geometry or the constraint")

    if c.ctype == "COINCIDENT":
        if ka != "point" and kb == "point":
            a, b, ka, kb = b, a, kb, ka
        needs(ka == "point" and kb is not None, "a point and a point, curve or the origin")
        if kb == "point":
            c.removes = 2
            want(float(np.linalg.norm(a.p - b.p)), 0.0)
        elif kb == "line":
            c.removes = 1
            want(_dist_point_line(a.p, b.p0, b.p1), 0.0)
        else:
            c.removes = 1
            want(float(np.linalg.norm(a.p - b.c)), b.r)
    elif c.ctype in ("HORIZONTAL", "VERTICAL"):
        ax = 1 if c.ctype == "HORIZONTAL" else 0
        c.removes = 1
        if b is None:
            needs(ka == "line", "a line, or two points")
            want(float(abs(a.p1[ax] - a.p0[ax])), 0.0)
        else:
            needs(ka == "point" and kb == "point", "a line, or two points")
            want(float(abs(a.p[ax] - b.p[ax])), 0.0)
    elif c.ctype in ("PARALLEL", "PERPENDICULAR"):
        needs(ka == "line" and kb == "line", "two lines")
        c.removes = 1
        u, v = _unit(a.p0, a.p1), _unit(b.p0, b.p1)
        val = abs(float(u[0] * v[1] - u[1] * v[0])) if c.ctype == "PARALLEL" else abs(float(u @ v))
        if val > ta:
            bad(f"the drawn lines are {math.degrees(math.acos(min(1.0, abs(float(u @ v))))):.6g} deg apart")
    elif c.ctype == "TANGENT":
        if ka in curve and kb == "line":
            a, b, ka, kb = b, a, kb, ka
        needs(ka in ("line", *curve) and kb in curve, "a line or circle/arc, and a circle/arc")
        c.removes = 1
        if ka == "line":
            want(_dist_point_line(b.c, a.p0, a.p1), b.r)
        else:
            d = float(np.linalg.norm(a.c - b.c))
            if min(abs(d - (a.r + b.r)), abs(d - abs(a.r - b.r))) > tl:
                bad(f"circles {c.first} and {c.second} do not touch (centers {d * 1000:.6g} mm apart, radii "
                    f"{a.r * 1000:.6g} and {b.r * 1000:.6g} mm)")
    elif c.ctype == "EQUAL":
        c.removes = 1
        if ka == "line" and kb == "line":
            want(float(np.linalg.norm(a.p1 - a.p0)), float(np.linalg.norm(b.p1 - b.p0)))
        else:
            needs(ka in curve and kb in curve, "two lines or two circles/arcs")
            want(a.r, b.r)
    elif c.ctype == "CONCENTRIC":
        if ka not in curve and kb in curve:
            a, b, ka, kb = b, a, kb, ka
        needs(ka in curve and kb in ("point", *curve), "a circle/arc and a circle/arc, point or the origin")
        c.removes = 2
        want(float(np.linalg.norm(a.c - (b.p if kb == "point" else b.c))), 0.0)
    elif c.ctype == "MIDPOINT":
        if ka == "line" and kb == "point":
            a, b, ka, kb = b, a, kb, ka
        needs(ka == "point" and kb == "line", "a point and a line")
        c.removes = 2
        want(float(np.linalg.norm(a.p - (b.p0 + b.p1) / 2)), 0.0)
    elif c.ctype == "FIX":
        needs(b is None, "one point or curve")
        c.removes = ENTITY_DOF[ka]
    elif c.ctype == "LENGTH":
        needs(ka == "line" and b is None, "one line")
        c.removes = 1
        want(float(np.linalg.norm(a.p1 - a.p0)), mag(c.value))
    elif c.ctype in ("RADIUS", "DIAMETER"):
        needs(ka in curve and b is None, "one circle or arc")
        c.removes = 1
        want(a.r * (2 if c.ctype == "DIAMETER" else 1), mag(c.value))
    elif c.ctype == "ANGLE":
        needs(ka == "line" and kb == "line", "two lines")
        c.removes = 1
        u, v = _unit(a.p0, a.p1), _unit(b.p0, b.p1)
        theta = math.acos(max(-1.0, min(1.0, float(u @ v))))
        target = mag(c.value)
        if min(abs(theta - target), abs(math.pi - theta - target)) > ta:
            bad(f"the drawn lines are {math.degrees(theta):.6g} deg (or {180 - math.degrees(theta):.6g} deg) apart "
                f"but the constraint says {math.degrees(target):.6g} deg")
    elif c.ctype == "DISTANCE":
        c.removes = 1
        target = mag(c.value)
        if ka == "line" and kb == "point":
            a, b, ka, kb = b, a, kb, ka
        if ka == "point" and kb == "point":
            d = b.p - a.p
            actual = {"MINIMUM": float(np.linalg.norm(d)), "HORIZONTAL": abs(float(d[0])),
                      "VERTICAL": abs(float(d[1]))}[c.direction]
            want(actual, target)
        elif ka == "point" and kb == "line":
            if c.direction != "MINIMUM":
                bad("a point-to-line distance must use DimensionDirection.MINIMUM")
            want(_dist_point_line(a.p, b.p0, b.p1), target)
        elif ka == "line" and kb == "line":
            if c.direction != "MINIMUM":
                bad("a distance between lines must use DimensionDirection.MINIMUM")
            u, v = _unit(a.p0, a.p1), _unit(b.p0, b.p1)
            if abs(float(u[0] * v[1] - u[1] * v[0])) > ta:
                bad("a distance between two lines needs parallel lines")
            want(_dist_point_line(b.p0, a.p0, a.p1), target)
        else:
            needs(False, "two points, a point and a line, or two parallel lines")


def implicit_removed(sk) -> int:
    """Degrees of freedom removed by what a compound entity is: rectangle corners and sides, polyline joints."""
    removed = 0
    groups: dict[str, list] = {}
    for e in sk.entities:
        if e.parent:
            groups.setdefault(e.parent, []).append(e)
    for parent, ents in groups.items():
        pts = [(np.asarray(e.geom["p0"].a, float), np.asarray(e.geom["p1"].a, float)) for e in ents]
        for (_, end), (start, _) in zip(pts, pts[1:] + pts[:1]):
            if float(np.linalg.norm(end - start)) < 1e-9 and len(pts) > 1:
                removed += 2
        removed += sum(1 for d in sk.dims if d["type"] in ("HORIZONTAL", "VERTICAL")
                       and d["entity"].rsplit(".", 1)[0] == parent)
    return removed


def degrees_of_freedom(sk) -> int:
    """Degrees of freedom left in the sketch (an estimate: redundant constraints are not detected)."""
    total = sum(ENTITY_DOF.get(e.kind, 0) for e in sk.entities)
    return total - implicit_removed(sk) - sum(c.removes for c in sk.constraints)


def validate(sk) -> None:
    """Check every constraint of sketch `sk` (called by skSolve) and record its degrees of freedom."""
    refs = sketch_refs(sk)
    for c in sk.constraints:
        try:
            check(sk, c, refs)
        except FSError as e:
            if not e.line and c.line:
                e.line = c.line
            raise
    sk.dof = degrees_of_freedom(sk)


def describe(sk) -> str:
    n = len(sk.constraints)
    dof = sk.dof
    state = ("fully constrained" if dof == 0 else
             f"{dof} degrees of freedom left (not fully constrained)" if dof > 0 else
             f"{-dof} more constraints than degrees of freedom (some are redundant, or it is over-constrained)")
    return f"sketch \"{sk.name}\": {n} constraints from the script, {state}"


def point_id(sk, ref: str) -> str:
    """Onshape's id for script point ref `ref`: an arc's start/end follow its counter-clockwise direction."""
    name, _, end = ref.rpartition(".")
    if end in ("start", "end"):
        e = next((e for e in sk.entities if e.name == name and e.kind == "arc"), None)
        if e is not None and e.geom.get("flipped"):
            return f"{name}.{'end' if end == 'start' else 'start'}"
    return ref


def vec2(v) -> Vec:
    return v
