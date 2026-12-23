"""Tree JSON (`fsgen studio tree`): a Part Studio script as a documented feature tree another CAD program can open.

Format `fsgen-tree/1`, described in docs/REFERENCE.md ("Tree JSON"). It holds the variables, the sketches with every
constraint the push would send (the script's own, or the ones fsgen generates) and the extrudes, so a CAD program
such as Shapetree can open a tree an AI wrote for fsgen as editable features. `from_tree` turns the JSON back into a
script; the tests check that the round trip builds the same part.

Covered: variables, sketches on Top/Front/Right, extrudes (BLIND / THROUGH_ALL, symmetric, second direction,
scopes), revolves, fillets, equal-offset chamfers, offset planes (and sketches on them), and feature mirrors and
linear/circular feature patterns, shells, sketches on part faces, lofts, helices and sweeps. Edges and axes are given both as the script's query and as
world-space picks from the local build, so a program without Onshape's queries can find them. The first other
feature stops the tree (`stoppedAt`); the features before it are still written.
"""
from __future__ import annotations

import ast
import json

import numpy as np
import math
import operator
import re

from ..fslite.values import EnumVal, Q, expr_of, mag
from .build import sketch_json
from .constraints import point_id
from .script import DEFAULT_PLANES, FeatureRec, QText, TraceResult

FORMAT = "fsgen-tree/1"
UNIT_SI = {"mm": 1e-3, "cm": 1e-2, "m": 1.0, "in": 0.0254, "deg": math.pi / 180}
FS_UNITS = {"mm": "millimeter", "cm": "centimeter", "m": "meter", "in": "inch", "deg": "degree"}
REVOLVE_KEYS = {"entities", "axis", "fullRevolve", "angle", "symmetric", "oppositeDirection", "operationType",
                "defaultScope", "booleanScope", "bodyType"}
FILLET_KEYS = {"entities", "radius", "tangentPropagation", "filletType"}
CHAMFER_KEYS = {"entities", "width", "chamferType", "tangentPropagation"}
LOFT_KEYS = {"bodyType", "operationType", "sheetProfilesArray", "defaultScope", "booleanScope"}
SWEEP_KEYS = {"bodyType", "operationType", "profiles", "path", "defaultScope", "booleanScope"}
HELIX_KEYS = {"axisType", "edge", "axis", "pathType", "revolutions", "helicalPitch", "height", "handedness",
              "startAngle", "startRadius", "oppositeDirection", "startType", "endType"}
SHELL_KEYS = {"entities", "thickness", "oppositeDirection"}
PLANE_KEYS = {"entities", "cplaneType", "offset", "oppositeDirection"}
PATTERN_KEYS = {"patternType", "instanceFunction", "mirrorPlane", "directionOne", "distance", "instanceCount",
                "oppositeDirection", "axis", "angle", "equalSpace", "fullFeaturePattern"}
EXTRUDE_KEYS = {"entities", "operationType", "endBound", "depth", "oppositeDirection", "symmetric",
                "hasSecondDirection", "secondDirectionBound", "secondDirectionDepth", "defaultScope", "booleanScope"}


class TreeError(Exception):
    pass


# ------------------------------------------------------------------ Onshape expressions -> numbers
_OPS = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul, ast.Div: operator.truediv,
        ast.Pow: operator.pow}
_FUNCS = {"sqrt": math.sqrt, "abs": abs, "sin": math.sin, "cos": math.cos, "tan": math.tan}


def evaluate(expr: str, values: dict[str, float]) -> float:
    """Value (SI: m, rad) of an Onshape expression like "#width / 2 + 5 mm"; `values` are SI too."""
    py = re.sub(r"#(\w+)", lambda m: f"__v_{m.group(1)}", expr)
    py = re.sub(r"(?<![\w.])(\d+(?:\.\d+)?(?:[eE][-+]?\d+)?)\s*(mm|cm|m|in|deg)\b",
                lambda m: f"({m.group(1)} * {UNIT_SI[m.group(2)]!r})", py)
    py = py.replace("^", "**")
    try:
        node = ast.parse(py, mode="eval").body
    except SyntaxError as e:
        raise TreeError(f"cannot read expression {expr!r}") from e

    def ev(n):
        if isinstance(n, ast.Constant) and isinstance(n.value, (int, float)):
            return float(n.value)
        if isinstance(n, ast.Name) and n.id.startswith("__v_"):
            name = n.id[4:]
            if name not in values:
                raise TreeError(f"expression {expr!r} uses unknown variable #{name}")
            return values[name]
        if isinstance(n, ast.BinOp) and type(n.op) in _OPS:
            return _OPS[type(n.op)](ev(n.left), ev(n.right))
        if isinstance(n, ast.UnaryOp) and isinstance(n.op, (ast.USub, ast.UAdd)):
            return -ev(n.operand) if isinstance(n.op, ast.USub) else ev(n.operand)
        if isinstance(n, ast.Call) and isinstance(n.func, ast.Name) and n.func.id in _FUNCS and len(n.args) == 1:
            return float(_FUNCS[n.func.id](ev(n.args[0])))
        raise TreeError(f"expression {expr!r}: unsupported syntax")
    return ev(node)


def _shown(v: float, kind: str) -> float:
    """SI value as written in the tree: mm for lengths, degrees for angles."""
    x = v * 1000 if kind == "LENGTH" else math.degrees(v) if kind == "ANGLE" else v
    return round(x, 9) + 0.0


def _mm(a) -> list[float]:
    return [round(float(c) * 1000, 9) + 0.0 for c in a]


# ------------------------------------------------------------------ script -> tree
class _Stop(Exception):
    pass


def _ref_name(text: str) -> str | None:
    m = re.fullmatch(r'makeId\("@@(.+?)@@"\)', text.strip())
    return m.group(1) if m else None


def _split_top(args: str) -> list[str]:
    out, depth, cur = [], 0, ""
    for ch in args:
        if ch in "([":
            depth += 1
        elif ch in ")]":
            depth -= 1
        if ch == "," and depth == 0:
            out.append(cur.strip())
            cur = ""
        else:
            cur += ch
    if cur.strip():
        out.append(cur.strip())
    return out


def _regions(q: QText, sketches: set[str]) -> tuple[str, dict]:
    """(sketch name, regions) of an extrude's "entities" query."""
    text = q.text
    m = re.fullmatch(r"qSketchRegion\((.+?)(?:, (true|false))?\)", text)
    if m and _ref_name(m.group(1)) in sketches:
        return _ref_name(m.group(1)), {"kind": "outer" if m.group(2) == "true" else "all"}
    m = re.fullmatch(r"qUnion\(\[(.*)\]\)", text)
    parts = _split_top(m.group(1)) if m else [text]
    sketch, points = None, []
    for p in parts:
        m = re.fullmatch(r"qContainsPoint\(qSketchRegion\((.+?)\), vector\(([^)]*)\) \* millimeter\)", p)
        if not m or _ref_name(m.group(1)) not in sketches:
            raise _Stop(f"regions {text} are not covered (use all regions, outer regions or qContainsPoint)")
        name = _ref_name(m.group(1))
        if sketch not in (None, name):
            raise _Stop("regions from more than one sketch are not covered yet")
        sketch = name
        points.append([float(c) + 0.0 for c in m.group(2).split(",")])
    return sketch, {"kind": "points", "points": points}


def _scope(q: QText) -> list[str]:
    m = re.fullmatch(r"qUnion\(\[(.*)\]\)", q.text)
    parts = _split_top(m.group(1)) if m else [q.text]
    names = []
    for p in parts:
        m = re.fullmatch(r"qCreatedBy\((.+?), EntityType\.BODY\)", p)
        if not m or _ref_name(m.group(1)) is None:
            raise _Stop(f"boolean scope {q.text} is not covered (use bodies of features)")
        names.append(_ref_name(m.group(1)))
    return names


def script_query(q: QText) -> str:
    """A traced query as script text (`makeId("@@Base@@")` -> `id + "Base"`)."""
    return re.sub(r'makeId\("@@(.+?)@@"\)', lambda m: f"id + {json.dumps(m.group(1))}", q.text)


def _face_point(face) -> list[float]:
    """A world point (mm) inside `face`: the middle of its parameter range, else the first inside point of a grid."""
    from OCP.BRepClass import BRepClass_FaceClassifier
    from OCP.BRepTools import BRepTools
    from OCP.gp import gp_Pnt2d
    from OCP.TopAbs import TopAbs_IN

    from ..fslite import geom as G
    f = G.TopoDS.Face(face)
    u0, u1, v0, v1 = BRepTools.UVBounds_s(f)
    surf = G.BRepAdaptor_Surface(f)
    for i, j in [(1, 1)] + [(a, b) for a in range(1, 8) for b in range(1, 8)]:
        n = 2 if (i, j) == (1, 1) else 8
        u, v = u0 + (u1 - u0) * i / n, v0 + (v1 - v0) * j / n
        if BRepClass_FaceClassifier(f, gp_Pnt2d(u, v), 1e-7).State() == TopAbs_IN:
            p = surf.Value(u, v)
            return _mm([p.X(), p.Y(), p.Z()])
    raise _Stop("no point inside one of its faces was found")


def _local_picks(tr: TraceResult):
    """Run the local build and record, per fillet/chamfer, a point on each edge it rounds (world mm, the middle of
    the edge, on the part as it is just before the feature), and per revolve its axis line."""
    from ..fslite import geom as G
    from .local import LocalBuilder

    class Recorder(LocalBuilder):
        def __init__(self):
            super().__init__()
            self.picks: dict[str, list] = {}
            self.axes: dict[str, dict] = {}
            self.frames: dict[str, dict] = {}  # mirror plane / pattern direction, world
            self.faces: dict[str, dict] = {}  # sketches on part faces: the face and fsgen's frame on it
            self.helices: dict[str, dict] = {}  # the helix each Helix feature makes, world

        def _frame(self, rec):
            p, what = rec.params, f"{rec.feature_type} \"{rec.name}\""
            if rec.feature_type == "mirror":
                pl = self.plane_of(p["mirrorPlane"], what)
                self.frames[rec.name] = {"origin": _mm(pl.origin), "normal": [round(float(c), 12) + 0.0 for c in pl.normal]}
            elif rec.feature_type == "linearPattern":
                d = self.direction_of(p["directionOne"], what)
                self.frames[rec.name] = {"direction": [round(float(c), 12) + 0.0 for c in d]}
            elif rec.feature_type == "circularPattern":
                ax = self.axis_of(p["axis"], what)
                self.frames[rec.name] = {"origin": _mm(ax.origin),
                                         "direction": [round(float(c), 12) + 0.0 for c in ax.direction]}

        def f_mirror(self, rec):
            self._frame(rec)
            super().f_mirror(rec)

        def f_linearPattern(self, rec):
            self._frame(rec)
            super().f_linearPattern(rec)

        def f_circularPattern(self, rec):
            self._frame(rec)
            super().f_circularPattern(rec)

        def _record(self, rec):
            picks = []
            for _, edges in self._edge_groups(rec.params.get("entities"), f"{rec.feature_type} \"{rec.name}\""):
                for e in edges:
                    c = G.BRepAdaptor_Curve(G.TopoDS.Edge(e))
                    pt = c.Value((c.FirstParameter() + c.LastParameter()) / 2)
                    picks.append({"point": _mm([pt.X(), pt.Y(), pt.Z()]), "curve": G.edge_geom(e).lower()})
            self.picks[rec.name] = picks

        def f_shell(self, rec):
            from ..fslite import geom as G
            faces = [e.shape for e in self.query(rec.params["entities"]) if e.kind == "FACE" and e.body is not None]
            self.picks[rec.name] = [{"point": _face_point(f), "surface": G.face_geom(f).lower()} for f in faces]
            super().f_shell(rec)

        def f_newSketch(self, rec):
            super().f_newSketch(rec)
            sk = rec.sketch
            if sk.origin_base is None and rec.name in self.sketch_planes:
                from ..fslite import geom as G
                from .script import face_sketch_frame
                pl = self.sketch_planes[rec.name]
                origin, x, y = face_sketch_frame(np.asarray(pl.origin, float), np.asarray(pl.normal, float))
                faces = [e.shape for e in self.query(sk.plane) if e.kind == "FACE"]
                self.faces[rec.name] = {
                    "point": _face_point(faces[0]) if faces else None, "origin": _mm(origin),
                    "normal": [round(float(c), 12) + 0.0 for c in pl.normal],
                    "x": [round(float(c), 12) + 0.0 for c in x], "y": [round(float(c), 12) + 0.0 for c in y]}

        def f_helix(self, rec):
            h = self.helix_def(rec)
            self.helices[rec.name] = {"origin": _mm(h["origin"]),
                                      "direction": [round(float(c), 12) + 0.0 for c in h["direction"]],
                                      "start": _mm(h["start"]), "turns": round(float(h["turns"]), 12) + 0.0,
                                      "pitch": round(float(h["pitch"]) * 1000, 9) + 0.0, "clockwise": h["clockwise"]}
            super().f_helix(rec)

        def f_fillet(self, rec):
            self._record(rec)
            super().f_fillet(rec)

        def f_chamfer(self, rec):
            self._record(rec)
            super().f_chamfer(rec)

        def f_revolve(self, rec):
            ax = self.axis_of(rec.params["axis"], f"revolve \"{rec.name}\" axis")
            self.axes[rec.name] = {"origin": _mm(ax.origin), "direction": [round(float(c), 12) + 0.0 for c in ax.direction]}
            super().f_revolve(rec)

    r = Recorder()
    r.build(tr)
    return r


class TreeWriter:
    def __init__(self, tr: TraceResult, local=None):
        self.tr = tr
        self.local = local
        self.values: dict[str, float] = {}  # variable -> SI value
        self.sketches: set[str] = set()
        self.features: set[str] = set()
        self.planes: set[str] = set()  # offset planes in the tree
        self.patternable: set[str] = set()  # features a feature pattern may repeat

    def quantity(self, expr: str, kind: str) -> dict:
        return {"expression": expr, "value": _shown(evaluate(expr, self.values), kind)}

    def variables(self) -> list[dict]:
        out = []
        for v in self.tr.variable_list:
            si = evaluate(v["expression"], self.values)
            self.values[v["name"]] = si
            out.append({"name": v["name"], "type": v["type"], "expression": v["expression"],
                        "value": _shown(si, v["type"]), "description": v.get("description", "")})
        return out

    def sketch(self, rec: FeatureRec) -> dict:
        sk = rec.sketch
        plane, face = sk.plane_name, None
        if plane not in DEFAULT_PLANES:
            m = re.fullmatch(r'qCreatedBy\((.+?), EntityType\.FACE\)', sk.plane.text)
            plane = _ref_name(m.group(1)) if m else None
            if plane not in self.planes:
                face = (self.local.faces if self.local else {}).get(rec.name)
                if face is None or face["point"] is None:
                    raise _Stop("its face could not be found in the local build")
                plane, face = "face", {"query": script_query(sk.plane), **face}
        ents = []
        for e in sk.entities:
            g = e.geom
            base = {"id": e.name, "kind": e.kind}
            if e.kind == "line":
                base.update(start=_mm(g["p0"].a), end=_mm(g["p1"].a))
            elif e.kind == "circle":
                base.update(center=_mm(g["c"].a), radius=round(mag(g["r"]) * 1000, 9) + 0.0)
            elif e.kind == "arc":
                tm = (g["t0"] + g["t1"]) / 2
                mid = [g["cx"] + g["r"] * math.cos(tm), g["cy"] + g["r"] * math.sin(tm)]
                base.update(start=_mm(g["p0"].a), mid=_mm(mid), end=_mm(g["p1"].a), center=_mm([g["cx"], g["cy"]]),
                            radius=round(g["r"] * 1000, 9) + 0.0)
            else:
                base.update(position=_mm(g["p"].a))
            base.update(construction=e.construction, of=e.parent)
            ents.append(base)
        cons, used = [], set()
        # what a push sends: the script's own, or fsgen's; a face sketch as if Onshape's frame were fsgen's, so its
        # dimensions run from the projected origin like on a default plane
        frame = (np.eye(2), np.zeros(2)) if face else None
        for c in sketch_json(sk, {}, frame=frame)["constraints"]:
            p = {q["parameterId"]: q for q in c["parameters"]}
            cid = re.sub(r"\W", "_", c["entityId"])
            while cid in used:
                cid += "_"
            used.add(cid)
            out = {"id": cid, "type": c["constraintType"], "first": point_id(sk, p["localFirst"]["value"])}
            if "localSecond" in p:
                out["second"] = point_id(sk, p["localSecond"]["value"])
            elif "externalSecond" in p:
                out["second"] = "origin"
            if c["constraintType"] == "DISTANCE":
                out["direction"] = p["direction"]["value"] if "direction" in p else "MINIMUM"
            if "length" in p:
                out["value"] = self.quantity(p["length"]["expression"], "LENGTH")
            elif "angle" in p:
                out["value"] = self.quantity(p["angle"]["expression"], "ANGLE")
            cons.append(out)
        self.sketches.add(rec.name)
        return {"type": "sketch", "name": rec.name, "line": rec.line, "plane": plane, "face": face,
                "constraintsFrom": "script" if sk.constraints else "fsgen", "entities": ents, "constraints": cons}

    def extrude(self, rec: FeatureRec) -> dict:
        p = rec.params
        extra = set(p) - EXTRUDE_KEYS
        if extra:
            raise _Stop(f"extrude options {sorted(extra)} are not covered yet")
        sketch, regions = _regions(p["entities"], self.sketches)
        bound = p["endBound"].name if isinstance(p.get("endBound"), EnumVal) else "BLIND"
        if bound not in ("BLIND", "THROUGH_ALL"):
            raise _Stop(f"end bound {bound} is not covered yet")
        op = p["operationType"].name if isinstance(p.get("operationType"), EnumVal) else "NEW"
        out = {"type": "extrude", "name": rec.name, "line": rec.line, "sketch": sketch, "regions": regions,
               "operation": op, "endBound": bound,
               "depth": self.quantity(expr_of(p.get("depth", Q(0.025, (1, 0)))), "LENGTH") if bound == "BLIND" else None,
               "oppositeDirection": bool(p.get("oppositeDirection", False)), "symmetric": bool(p.get("symmetric", False)),
               "scope": None, "secondDirection": None}
        if p.get("hasSecondDirection"):
            b2 = p["secondDirectionBound"].name if isinstance(p.get("secondDirectionBound"), EnumVal) else "BLIND"
            if b2 not in ("BLIND", "THROUGH_ALL"):
                raise _Stop(f"second direction bound {b2} is not covered yet")
            out["secondDirection"] = {"endBound": b2, "depth": self.quantity(
                expr_of(p.get("secondDirectionDepth", Q(0.025, (1, 0)))), "LENGTH") if b2 == "BLIND" else None}
        out["scope"] = self._scope_of(p, op)
        return out

    def _scope_of(self, p, op):
        if op != "NEW" and p.get("defaultScope") is False:
            scope = _scope(p["booleanScope"]) if p.get("booleanScope") is not None else []
            unknown = [n for n in scope if n not in self.features]
            if unknown:
                raise _Stop(f"boolean scope names {unknown}, which are not earlier features")
            return scope
        return None

    def _edges(self, rec) -> dict:
        picks = (self.local.picks if self.local else {}).get(rec.name)
        if not picks:
            raise _Stop("its edges could not be found in the local build")
        return {"query": script_query(rec.params["entities"]), "picks": picks}

    def revolve(self, rec: FeatureRec) -> dict:
        p = rec.params
        extra = set(p) - REVOLVE_KEYS
        if extra:
            raise _Stop(f"revolve options {sorted(extra)} are not covered yet")
        if isinstance(p.get("bodyType"), EnumVal) and p["bodyType"].name != "SOLID":
            raise _Stop(f"revolve body type {p['bodyType'].name} is not covered yet")
        sketch, regions = _regions(p["entities"], self.sketches)
        ax = (self.local.axes if self.local else {}).get(rec.name)
        if ax is None:
            raise _Stop("its axis could not be found in the local build")
        axis = {"query": script_query(p["axis"]), "line": ax, "sketchLine": None}
        m = re.fullmatch(r'sketchEntityQuery\((.+?), EntityType\.EDGE, "(.+?)"\)', p["axis"].text)
        if m and _ref_name(m.group(1)) in self.sketches:
            axis["sketchLine"] = {"sketch": _ref_name(m.group(1)), "entity": m.group(2)}
        op = p["operationType"].name if isinstance(p.get("operationType"), EnumVal) else "NEW"
        full = bool(p.get("fullRevolve", True))
        return {"type": "revolve", "name": rec.name, "line": rec.line, "sketch": sketch, "regions": regions,
                "axis": axis, "operation": op, "full": full,
                "angle": None if full else self.quantity(expr_of(p.get("angle", Q(math.radians(30), (0, 1)))), "ANGLE"),
                "symmetric": bool(p.get("symmetric", False)) and not full,
                "oppositeDirection": bool(p.get("oppositeDirection", False)), "scope": self._scope_of(p, op)}

    def fillet(self, rec: FeatureRec) -> dict:
        p = rec.params
        extra = set(p) - FILLET_KEYS
        if extra:
            raise _Stop(f"fillet options {sorted(extra)} are not covered yet")
        if isinstance(p.get("filletType"), EnumVal) and p["filletType"].name != "EDGE":
            raise _Stop(f"fillet type {p['filletType'].name} is not covered yet")
        return {"type": "fillet", "name": rec.name, "line": rec.line, "edges": self._edges(rec),
                "radius": self.quantity(expr_of(p.get("radius", Q(0.005, (1, 0)))), "LENGTH"),
                "tangentPropagation": bool(p.get("tangentPropagation", True))}

    def chamfer(self, rec: FeatureRec) -> dict:
        p = rec.params
        extra = set(p) - CHAMFER_KEYS
        if extra:
            raise _Stop(f"chamfer options {sorted(extra)} are not covered yet")
        if isinstance(p.get("chamferType"), EnumVal) and p["chamferType"].name != "EQUAL_OFFSETS":
            raise _Stop(f"chamfer type {p['chamferType'].name} is not covered yet (equal offsets only)")
        return {"type": "chamfer", "name": rec.name, "line": rec.line, "edges": self._edges(rec),
                "width": self.quantity(expr_of(p.get("width", Q(0.005, (1, 0)))), "LENGTH"),
                "tangentPropagation": bool(p.get("tangentPropagation", True))}

    def _solid(self, rec, keys):
        p = rec.params
        extra = set(p) - keys
        if extra:
            raise _Stop(f"{rec.feature_type} options {sorted(extra)} are not covered yet")
        if isinstance(p.get("bodyType"), EnumVal) and p["bodyType"].name != "SOLID":
            raise _Stop(f"{rec.feature_type} body type {p['bodyType'].name} is not covered yet")
        op = p["operationType"].name if isinstance(p.get("operationType"), EnumVal) else "NEW"
        return op, self._scope_of(p, op)

    def loft(self, rec: FeatureRec) -> dict:
        op, scope = self._solid(rec, LOFT_KEYS)
        profiles = []
        for item in rec.params.get("sheetProfilesArray") or []:
            if set(item) - {"sheetProfileEntities"}:
                raise _Stop(f"loft profile options {sorted(set(item) - {'sheetProfileEntities'})} are not covered yet")
            sketch, regions = _regions(item["sheetProfileEntities"], self.sketches)
            profiles.append({"sketch": sketch, "regions": regions})
        return {"type": "loft", "name": rec.name, "line": rec.line, "profiles": profiles, "operation": op,
                "scope": scope}

    def sweep(self, rec: FeatureRec) -> dict:
        op, scope = self._solid(rec, SWEEP_KEYS)
        sketch, regions = _regions(rec.params["profiles"], self.sketches)
        path = rec.params["path"]
        m = re.fullmatch(r"qCreatedBy\((.+?), EntityType\.EDGE\)", path.text)
        feature = _ref_name(m.group(1)) if m else None
        return {"type": "sweep", "name": rec.name, "line": rec.line, "sketch": sketch, "regions": regions,
                "path": {"query": script_query(path), "feature": feature if feature in self.features else None},
                "operation": op, "scope": scope}

    def helix(self, rec: FeatureRec) -> dict:
        p = rec.params
        extra = set(p) - HELIX_KEYS
        if extra:
            raise _Stop(f"helix options {sorted(extra)} are not covered yet")
        world = (self.local.helices if self.local else {}).get(rec.name)
        if world is None:
            raise _Stop("the helix could not be built locally")
        name = lambda k, d: p[k].name if isinstance(p.get(k), EnumVal) else d
        axis_type = name("axisType", "SURFACE")
        out = {"type": "helix", "name": rec.name, "line": rec.line, "axisType": axis_type,
               "pathType": name("pathType", "TURNS"), "handedness": name("handedness", "CW"),
               "oppositeDirection": bool(p.get("oppositeDirection", False)), "world": world}
        ref = p.get("edge") if axis_type == "CIRCLE" else p.get("axis")
        out["reference"] = {"query": script_query(ref), "sketchEntity": None} if ref is not None else None
        if ref is not None:
            m = re.fullmatch(r'sketchEntityQuery\((.+?), EntityType\.EDGE, "(.+?)"\)', ref.text)
            if m and _ref_name(m.group(1)) in self.sketches:
                out["reference"]["sketchEntity"] = {"sketch": _ref_name(m.group(1)), "entity": m.group(2)}
        for key, kind in (("revolutions", "NUMBER"), ("helicalPitch", "LENGTH"), ("height", "LENGTH"),
                          ("startAngle", "ANGLE"), ("startRadius", "LENGTH")):
            if key in p:
                out[key] = self.quantity(expr_of(p[key]), kind)
        for key in ("startType", "endType"):
            if key in p:
                out[key] = name(key, None)
        return out

    def shell(self, rec: FeatureRec) -> dict:
        p = rec.params
        extra = set(p) - SHELL_KEYS
        if extra:
            raise _Stop(f"shell options {sorted(extra)} are not covered yet")
        picks = (self.local.picks if self.local else {}).get(rec.name)
        if not picks:
            raise _Stop("its faces could not be found in the local build")
        return {"type": "shell", "name": rec.name, "line": rec.line,
                "faces": {"query": script_query(p["entities"]), "picks": picks},
                "thickness": self.quantity(expr_of(p.get("thickness", Q(0.0025, (1, 0)))), "LENGTH"),
                "oppositeDirection": bool(p.get("oppositeDirection", False))}

    def plane(self, rec: FeatureRec) -> dict:
        p = rec.params
        extra = set(p) - PLANE_KEYS
        if extra:
            raise _Stop(f"plane options {sorted(extra)} are not covered yet")
        if isinstance(p.get("cplaneType"), EnumVal) and p["cplaneType"].name != "OFFSET":
            raise _Stop(f"plane type {p['cplaneType'].name} is not covered yet (offset planes only)")
        base = None
        for d in DEFAULT_PLANES:
            if p["entities"].text == f'qCreatedBy(makeId("{d}"), EntityType.FACE)':
                base = d
        if base is None:
            m = re.fullmatch(r'qCreatedBy\((.+?), EntityType\.FACE\)', p["entities"].text)
            base = _ref_name(m.group(1)) if m else None
            if base not in self.planes:
                raise _Stop("planes offset from part faces are not covered yet")
        self.planes.add(rec.name)
        return {"type": "plane", "name": rec.name, "line": rec.line, "base": base,
                "offset": self.quantity(expr_of(p.get("offset", Q(0.025, (1, 0)))), "LENGTH"),
                "oppositeDirection": bool(p.get("oppositeDirection", False))}

    def pattern(self, rec: FeatureRec) -> dict:
        p = rec.params
        extra = set(p) - PATTERN_KEYS
        if extra:
            raise _Stop(f"{rec.feature_type} options {sorted(extra)} are not covered yet")
        if not (isinstance(p.get("patternType"), EnumVal) and p["patternType"].name == "FEATURE"):
            raise _Stop("part and face patterns are not covered yet (feature patterns only)")
        if p.get("fullFeaturePattern") is False:
            raise _Stop("feature patterns that copy geometry (fullFeaturePattern false) are not covered yet")
        names = [".".join(x) for x in p.get("instanceFunction") or []]
        bad = [n for n in names if n not in self.patternable]
        if bad or not names:
            raise _Stop(f"it repeats {bad or 'nothing'}, which are not earlier extrudes, revolves or patterns")
        frame = (self.local.frames if self.local else {}).get(rec.name)
        if frame is None:
            raise _Stop("its plane, direction or axis could not be found in the local build")
        out = {"type": rec.feature_type, "name": rec.name, "line": rec.line, "features": names}
        if rec.feature_type == "mirror":
            out["plane"] = {"query": script_query(p["mirrorPlane"]), **frame}
        elif rec.feature_type == "linearPattern":
            out.update(direction={"query": script_query(p["directionOne"]), "vector": frame["direction"]},
                       distance=self.quantity(expr_of(p.get("distance", Q(0.025, (1, 0)))), "LENGTH"),
                       count=self.quantity(expr_of(p.get("instanceCount", 2)), "NUMBER"),
                       oppositeDirection=bool(p.get("oppositeDirection", False)))
        else:
            out.update(axis={"query": script_query(p["axis"]), "line": frame},
                       angle=self.quantity(expr_of(p.get("angle", Q(2 * math.pi, (0, 1)))), "ANGLE"),
                       count=self.quantity(expr_of(p.get("instanceCount", 4)), "NUMBER"),
                       equalSpace=bool(p.get("equalSpace", True)), oppositeDirection=bool(p.get("oppositeDirection", False)))
        return out

    def write(self, name: str, script: str = "", fsgen_version: str = "unknown") -> dict:
        tree = {"format": FORMAT, "name": name, "fsgenVersion": fsgen_version, "script": script,
                "units": {"length": "mm", "angle": "deg"}, "variables": self.variables(), "features": [],
                "stoppedAt": None}
        for rec in self.tr.features:
            try:
                if rec.feature_type == "newSketch":
                    f = self.sketch(rec)
                elif rec.feature_type in ("extrude", "revolve", "fillet", "chamfer", "shell", "loft", "sweep", "helix"):
                    f = getattr(self, rec.feature_type)(rec)
                elif rec.feature_type == "cPlane":
                    f = self.plane(rec)
                elif rec.feature_type in ("mirror", "linearPattern", "circularPattern"):
                    f = self.pattern(rec)
                else:
                    raise _Stop(f"{rec.feature_type} is not covered yet")
            except _Stop as e:
                tree["stoppedAt"] = {"name": rec.name, "type": rec.feature_type, "line": rec.line, "reason": str(e)}
                break
            tree["features"].append(f)
            self.features.add(rec.name)
            if f["type"] in ("extrude", "revolve", "loft", "sweep", "mirror", "linearPattern", "circularPattern"):
                self.patternable.add(rec.name)
        return tree


def to_tree(tr: TraceResult, name: str, script: str = "") -> dict:
    if not tr.ok:
        raise TreeError(f"script error: {tr.error}")
    if any(f.feature_type == "assignVariable" for f in tr.features):
        raise TreeError("trace the script with variables in a Variable Studio (variables_mode \"studio\")")
    from .bundle import _fsgen_version
    return TreeWriter(tr, _local_picks(tr)).write(name, script, _fsgen_version())


# ------------------------------------------------------------------ tree -> script
def fs_expr(expr: str) -> str:
    """Onshape expression -> script expression ("#w - 20 mm" -> "#w - (20 * millimeter)")."""
    return re.sub(r"(?<![\w.])(\d+(?:\.\d+)?(?:[eE][-+]?\d+)?)\s*(mm|cm|m|in|deg)\b",
                  lambda m: f"({m.group(1)} * {FS_UNITS[m.group(2)]})", expr)


def _n(v: float) -> str:
    return f"{float(v):.12g}"


def _pt(p) -> str:
    return f"vector({_n(p[0])}, {_n(p[1])}) * millimeter"


def _plane_fs(name: str) -> str:
    if name in DEFAULT_PLANES:
        return f'qCreatedBy(makeId("{name}"), EntityType.FACE)'
    return f"qCreatedBy(id + {json.dumps(name)}, EntityType.FACE)"


def _regions_fs(f) -> str:
    sk = f'id + {json.dumps(f["sketch"])}'
    r = f["regions"]
    if r["kind"] == "all":
        return f"qSketchRegion({sk})"
    if r["kind"] == "outer":
        return f"qSketchRegion({sk}, true)"
    qs = [f"qContainsPoint(qSketchRegion({sk}), vector({', '.join(_n(c) for c in p)}) * millimeter)" for p in r["points"]]
    return qs[0] if len(qs) == 1 else f"qUnion([{', '.join(qs)}])"


def _scope_fs(f) -> list[str]:
    if f.get("scope") is None:
        return []
    bodies = [f'qCreatedBy(id + {json.dumps(n)}, EntityType.BODY)' for n in f["scope"]]
    scope = bodies[0] if len(bodies) == 1 else f"qUnion([{', '.join(bodies)}])"
    return ['"defaultScope" : false', f'"booleanScope" : {scope}']


def _query_fs(q: str) -> str:
    """A tree's query text in a script; sketch entity ids lose their dots like the entities do."""
    return re.sub(r'(sketchEntityQuery\(.+?, EntityType\.EDGE, )"(.+?)"\)',
                  lambda m: m.group(1) + json.dumps(m.group(2).replace(".", "_")) + ")", q)


def from_tree(tree: dict) -> str:
    """A Part Studio script that builds the tree (sketches as separate segments with every constraint)."""
    if tree.get("format") != FORMAT:
        raise TreeError(f"not an {FORMAT} file (format: {tree.get('format')!r})")
    out = ["FeatureScript 3083;", 'import(path : "onshape/std/common.fs", version : "3083.0");', "",
           f"// {tree.get('name', '')}: written by fsgen from a tree JSON (fsgen studio from-tree)",
           "export function build(context is Context, id is Id)", "{"]
    for v in tree.get("variables", []):
        desc = f", {json.dumps(v['description'])}" if v.get("description") else ""
        out.append(f'    variable(context, {json.dumps(v["name"])}, {fs_expr(v["expression"])}{desc});')
    origin = 'qCreatedBy(makeId("Origin"), EntityType.VERTEX)'
    for i, f in enumerate(tree.get("features", [])):
        name = json.dumps(f["name"])
        if f["type"] == "sketch":
            var = f"sketch{i}"
            sp = _query_fs(f["face"]["query"]) if f["plane"] == "face" else _plane_fs(f["plane"])
            out.append(f'    var {var} = newSketch(context, id + {name}, {{ "sketchPlane" : {sp} }});')
            for e in f["entities"]:
                eid = json.dumps(e["id"].replace(".", "_"))
                c = ', "construction" : true' if e.get("construction") else ""
                if e["kind"] == "line":
                    out.append(f'    skLineSegment({var}, {eid}, {{ "start" : {_pt(e["start"])}, "end" : {_pt(e["end"])}{c} }});')
                elif e["kind"] == "circle":
                    out.append(f'    skCircle({var}, {eid}, {{ "center" : {_pt(e["center"])}, '
                               f'"radius" : {_n(e["radius"])} * millimeter{c} }});')
                elif e["kind"] == "arc":
                    out.append(f'    skArc({var}, {eid}, {{ "start" : {_pt(e["start"])}, "mid" : {_pt(e["mid"])}, '
                               f'"end" : {_pt(e["end"])}{c} }});')
                elif e["kind"] == "point":
                    out.append(f'    skPoint({var}, {eid}, {{ "position" : {_pt(e["position"])}{c} }});')
                else:
                    raise TreeError(f"sketch {f['name']}: unknown entity kind {e['kind']!r}")

            def ref(r):
                ent, _, part = r.rpartition(".") if r.rpartition(".")[2] in ("start", "end", "center") else (r, "", "")
                return (ent.replace(".", "_") + "." + part) if part else r.replace(".", "_")
            for c in f["constraints"]:
                m = [f'"constraintType" : ConstraintType.{c["type"]}', f'"localFirst" : {json.dumps(ref(c["first"]))}']
                if c.get("second") == "origin":
                    m.append(f'"externalSecond" : {origin}')
                elif c.get("second"):
                    m.append(f'"localSecond" : {json.dumps(ref(c["second"]))}')
                if c["type"] == "DISTANCE" and c.get("direction", "MINIMUM") != "MINIMUM":
                    m.append(f'"direction" : DimensionDirection.{c["direction"]}')
                if c.get("value"):
                    key = "angle" if c["type"] == "ANGLE" else "length"
                    m.append(f'"{key}" : {fs_expr(c["value"]["expression"])}')
                out.append(f'    skConstraint({var}, {json.dumps(c["id"])}, {{ {", ".join(m)} }});')
            out.append(f"    skSolve({var});")
        elif f["type"] == "extrude":
            m = [f'"entities" : {_regions_fs(f)}', f'"operationType" : NewBodyOperationType.{f["operation"]}',
                 f'"endBound" : BoundingType.{f["endBound"]}']
            if f.get("depth"):
                m.append(f'"depth" : {fs_expr(f["depth"]["expression"])}')
            if f.get("oppositeDirection"):
                m.append('"oppositeDirection" : true')
            if f.get("symmetric"):
                m.append('"symmetric" : true')
            if f.get("secondDirection"):
                s2 = f["secondDirection"]
                m += ['"hasSecondDirection" : true', f'"secondDirectionBound" : BoundingType.{s2["endBound"]}']
                if s2.get("depth"):
                    m.append(f'"secondDirectionDepth" : {fs_expr(s2["depth"]["expression"])}')
            m += _scope_fs(f)
            out.append(f'    extrude(context, id + {name}, {{ {", ".join(m)} }});')
        elif f["type"] == "loft":
            items = ", ".join(f'{{ "sheetProfileEntities" : {_regions_fs(pr)} }}' for pr in f["profiles"])
            m = [f'"operationType" : NewBodyOperationType.{f["operation"]}', f'"sheetProfilesArray" : [{items}]']
            m += _scope_fs(f)
            out.append(f'    loft(context, id + {name}, {{ {", ".join(m)} }});')
        elif f["type"] == "sweep":
            m = [f'"profiles" : {_regions_fs(f)}', f'"path" : {_query_fs(f["path"]["query"])}',
                 f'"operationType" : NewBodyOperationType.{f["operation"]}']
            m += _scope_fs(f)
            out.append(f'    sweep(context, id + {name}, {{ {", ".join(m)} }});')
        elif f["type"] == "helix":
            m = [f'"axisType" : AxisType.{f["axisType"]}']
            if f.get("reference"):
                m.append(f'"{"edge" if f["axisType"] == "CIRCLE" else "axis"}" : {_query_fs(f["reference"]["query"])}')
            m += [f'"pathType" : PathType.{f["pathType"]}', f'"handedness" : Direction.{f["handedness"]}']
            for key in ("revolutions", "helicalPitch", "height", "startAngle", "startRadius"):
                if f.get(key):
                    m.append(f'"{key}" : {fs_expr(f[key]["expression"])}')
            for key, enum in (("startType", "StartType"), ("endType", "EndType")):
                if f.get(key):
                    m.append(f'"{key}" : {enum}.{f[key]}')
            if f.get("oppositeDirection"):
                m.append('"oppositeDirection" : true')
            out.append(f'    helix(context, id + {name}, {{ {", ".join(m)} }});')
        elif f["type"] == "shell":
            m = [f'"entities" : {_query_fs(f["faces"]["query"])}', f'"thickness" : {fs_expr(f["thickness"]["expression"])}']
            if f.get("oppositeDirection"):
                m.append('"oppositeDirection" : true')
            out.append(f'    shell(context, id + {name}, {{ {", ".join(m)} }});')
        elif f["type"] == "plane":
            m = [f'"entities" : {_plane_fs(f["base"])}', f'"offset" : {fs_expr(f["offset"]["expression"])}']
            if f.get("oppositeDirection"):
                m.append('"oppositeDirection" : true')
            out.append(f'    cPlane(context, id + {name}, {{ {", ".join(m)} }});')
        elif f["type"] in ("mirror", "linearPattern", "circularPattern"):
            feats = ", ".join(f"id + {json.dumps(n)}" for n in f["features"])
            m = ['"patternType" : PatternType.FEATURE', f'"instanceFunction" : [{feats}]']
            if f["type"] == "mirror":
                m.append(f'"mirrorPlane" : {_query_fs(f["plane"]["query"])}')
            elif f["type"] == "linearPattern":
                m += [f'"directionOne" : {_query_fs(f["direction"]["query"])}',
                      f'"distance" : {fs_expr(f["distance"]["expression"])}',
                      f'"instanceCount" : {fs_expr(f["count"]["expression"])}']
            else:
                m += [f'"axis" : {_query_fs(f["axis"]["query"])}', f'"angle" : {fs_expr(f["angle"]["expression"])}',
                      f'"instanceCount" : {fs_expr(f["count"]["expression"])}']
                if not f.get("equalSpace", True):
                    m.append('"equalSpace" : false')
            if f.get("oppositeDirection"):
                m.append('"oppositeDirection" : true')
            out.append(f'    {f["type"]}(context, id + {name}, {{ {", ".join(m)} }});')
        elif f["type"] == "revolve":
            m = [f'"entities" : {_regions_fs(f)}', f'"axis" : {_query_fs(f["axis"]["query"])}',
                 f'"operationType" : NewBodyOperationType.{f["operation"]}', f'"fullRevolve" : {str(f["full"]).lower()}']
            if not f["full"]:
                m.append(f'"angle" : {fs_expr(f["angle"]["expression"])}')
            if f.get("symmetric"):
                m.append('"symmetric" : true')
            if f.get("oppositeDirection"):
                m.append('"oppositeDirection" : true')
            m += _scope_fs(f)
            out.append(f'    revolve(context, id + {name}, {{ {", ".join(m)} }});')
        elif f["type"] in ("fillet", "chamfer"):
            size = "radius" if f["type"] == "fillet" else "width"
            m = [f'"entities" : {_query_fs(f["edges"]["query"])}', f'"{size}" : {fs_expr(f[size]["expression"])}']
            if f["type"] == "chamfer":
                m.append('"chamferType" : ChamferType.EQUAL_OFFSETS')
            if not f.get("tangentPropagation", True):
                m.append('"tangentPropagation" : false')
            out.append(f'    {f["type"]}(context, id + {name}, {{ {", ".join(m)} }});')
        else:
            raise TreeError(f"feature {f['name']}: type {f['type']!r} is not covered")
    out.append("}")
    return "\n".join(out) + "\n"
