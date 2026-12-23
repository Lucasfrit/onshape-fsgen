"""Feature bundle: the requests `studio push` would send, written to a file instead (0 Onshape calls).

An app or tool that has its own way into Onshape (for example an Onshape App Store app, whose calls do not count
against the user's API allocation) inserts the bundle's features one by one and gets the same native tree as a
push. Format `fsgen-feature-bundle/1`, described in docs/REFERENCE.md ("Feature bundles").

References between features are tokens `{{fid:NAME}}`: replace each with the feature id Onshape returned for
the feature named NAME (always an earlier one).
"""
from __future__ import annotations

import json
import math
import re

import numpy as np

from .build import feature_json
from .script import TraceResult, face_sketch_frame

FORMAT = "fsgen-feature-bundle/1"
TOKEN = re.compile(r"\{\{fid:(.+?)\}\}")


def _fsgen_version() -> str:
    from importlib.metadata import PackageNotFoundError, version
    try:
        return version("fsgen")
    except PackageNotFoundError:
        return "unknown"


class _Tokens(dict):
    """Feature ids as `{{fid:NAME}}` tokens."""

    def get(self, k, default=None):
        return "{{fid:" + k + "}}"

    def __getitem__(self, k):
        return "{{fid:" + k + "}}"


def _quarter(deg: int):
    """(R, t) for a face whose Onshape x-axis is fsgen's x turned by `deg` about the face normal."""
    t = math.radians(deg)
    c, s = round(math.cos(t)), round(math.sin(t))
    return np.array([[c, s], [-s, c]], float), np.zeros(2)


def _clean(body: dict) -> dict:
    body.pop("_driven", None)
    body.pop("_dropped", None)
    return body


class BundleError(Exception):
    pass


def script_version(src: str) -> str | None:
    """The FeatureScript version a script declares (`FeatureScript 3083;`)."""
    m = re.search(r"^\s*FeatureScript\s+(\d+)\s*;", src, re.M)
    return m.group(1) if m else None


def make_bundle(tr: TraceResult, name: str, script: str = "", local=None, sketch_planes=None,
                fs_version: str | None = None) -> dict:
    """The bundle for traced script `tr`. `local`: LocalResult metrics to compare against; `sketch_planes`:
    the local builder's sketch planes (needed for sketches on part faces)."""
    if not tr.ok:
        raise BundleError(f"script error: {tr.error}")
    ids = _Tokens()
    features = []
    for rec in tr.features:
        entry = {"name": rec.name, "type": rec.feature_type, "line": rec.line,
                 "feature": _clean(feature_json(rec, ids)), "withoutDims": None, "face": None}
        sk = rec.sketch
        if sk is not None:
            entry["withoutDims"] = _clean(feature_json(rec, ids, with_dims=False))
        if sk is not None and sk.origin_base is None:
            pl = (sketch_planes or {}).get(rec.name)
            if pl is None:
                raise BundleError(f"sketch \"{rec.name}\" is on a part face: the bundle needs the local build to "
                                  "find that face")
            _, x, y = face_sketch_frame(np.asarray(pl.origin, float), np.asarray(pl.normal, float))
            variants = {str(d): _clean(feature_json(rec, ids, frame=_quarter(d))) for d in (0, 90, 180, 270)}
            plain = {str(d): _clean(feature_json(rec, ids, with_dims=False, frame=_quarter(d)))
                     for d in (0, 90, 180, 270)}
            entry["feature"] = variants["0"]
            entry["withoutDims"] = plain["0"]
            entry["face"] = {"planeQuery": sk.plane.resolve(ids), "fsgenX": [float(c) + 0.0 for c in x],
                             "fsgenY": [float(c) + 0.0 for c in y], "variants": variants,
                             "variantsWithoutDims": plain,
                             "odd": _clean(_odd_json(rec, ids))}
        features.append(entry)
    names = set()
    for f in features:  # every token must name an earlier feature (the app refuses anything else)
        for ref in TOKEN.findall(json.dumps(f)):
            if ref not in names:
                raise BundleError(f"feature \"{f['name']}\" refers to \"{ref}\", which is not an earlier feature")
        names.add(f["name"])
    vs = {"name": f"{name} variables", "variables": tr.variable_list} if tr.variable_list else None
    return {"format": FORMAT, "name": name, "fsgenVersion": _fsgen_version(), "featureScriptVersion": fs_version,
            "script": script,
            "variableStudio": vs, "features": features, "local": local}


def _odd_json(rec, ids):
    from .build import sketch_json
    return sketch_json(rec.sketch, ids, odd=True)


def bundle_file(path, name: str | None = None, variables_mode: str = "studio") -> tuple[dict, list[str]]:
    """Trace + local build of script `path`, then its bundle. Returns (bundle, notes)."""
    from pathlib import Path

    from .local import LocalBuilder
    from .script import trace

    path = Path(path)
    src = path.read_text()
    tr = trace(src, variables_mode)
    if not tr.ok:
        raise BundleError(f"script error: {tr.error}")
    lb = LocalBuilder()
    # the local build always reads variables as values (it has no Variable features); the geometry is the same
    loc = lb.build(tr if variables_mode == "studio" else trace(src, "studio"))
    notes = []
    if not loc.ok:
        notes.append(f"local build failed ({loc.error}); the bundle has no local volume to compare against")
    elif loc.partial:
        notes.append("some features were not built locally; the local volume is incomplete")
    local = loc.metrics() if loc.ok else None
    b = make_bundle(tr, name or path.stem, path.name, local, lb.sketch_planes, script_version(src))
    return b, notes
