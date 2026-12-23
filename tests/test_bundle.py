"""Feature bundles (`fsgen studio bundle`): exactly the requests a push sends, written to a file (offline)."""
import json
import re
from pathlib import Path

import numpy as np
import pytest

from fsgen import costmodel
from fsgen.costmodel import fake_onshape
from fsgen.native import build as nb
from fsgen.native.bundle import FORMAT, TOKEN, BundleError, bundle_file, make_bundle
from fsgen.native.script import trace

ROOT = Path(__file__).resolve().parent.parent
EXAMPLES = ROOT / "examples" / "native"
GOLDEN = Path(__file__).resolve().parent / "bundles"
CASES = ["plate", "face_sketches", "constrained_bracket"]


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("ONSHAPE_ACCESS_KEY", "a")
    monkeypatch.setenv("ONSHAPE_SECRET_KEY", "b")
    monkeypatch.delenv("ONSHAPE_RUN_BUDGET", raising=False)


def fill(obj, fids):
    """Replace the bundle's {{fid:NAME}} tokens with feature ids, as an app does."""
    return json.loads(TOKEN.sub(lambda m: fids[m.group(1)], json.dumps(obj)))


@pytest.mark.parametrize("case", CASES)
def test_golden_bundles_are_current(case):
    """tests/bundles/*.json are what an app is tested against. Regenerate after a deliberate change with
    `fsgen studio bundle examples/native/<case>.fs --out tests/bundles/<case>.json`."""
    b, _ = bundle_file(EXAMPLES / f"{case}.fs")
    golden = json.loads((GOLDEN / f"{case}.json").read_text())
    for k in ("fsgenVersion", "local"):
        b.pop(k), golden.pop(k)
    assert b == golden


@pytest.mark.parametrize("case", CASES)
def test_bundle_equals_what_push_sends(case, env, monkeypatch):
    b, _ = bundle_file(EXAMPLES / f"{case}.fs")
    assert b["format"] == FORMAT and b["featureScriptVersion"] == "3083" and b["local"]["volume_mm3"] > 0
    faces = {f["name"]: f["face"] for f in b["features"] if f["face"]}
    # Onshape's x-axis on each face: fsgen's turned by 90 degrees (the push then sends the "90" variant)
    sent, answers = [], {}

    def face_plane(o, st, q, rollback=None):
        f = next(f for f in faces.values() if TOKEN.sub(lambda m: answers[m.group(1)], f["planeQuery"]) == q)
        return np.zeros(3), np.cross(f["fsgenX"], f["fsgenY"]), np.array(f["fsgenY"])
    monkeypatch.setattr(nb, "face_plane", face_plane)
    orig = costmodel.FakeOnshape.request

    def record(self, method, url, json=None, **kw):
        r = orig(self, method, url, json=json, **kw)
        if method == "POST" and url.endswith("/features"):
            sent.append(json["feature"])
            answers[json["feature"]["name"]] = r.json()["feature"]["featureId"]
        elif method == "POST" and url.endswith("/variables"):
            sent.append({"variables": json})
        return r
    monkeypatch.setattr(costmodel.FakeOnshape, "request", record)
    from fsgen.onshape import Onshape
    with fake_onshape():
        o = Onshape()
        st = nb.get_studio(o, "T", "a" * 24, "b" * 24, fresh=True)
        assert nb.push_trace(o, st, trace((EXAMPLES / f"{case}.fs").read_text()), log=lambda s: None).ok
    assert sent[0] == {"variables": b["variableStudio"]["variables"]}
    fids, expected = {}, []
    for f in b["features"]:
        # Onshape names variables from a template; the app reads the id Onshape returns, keyed by bundle name
        body = f["face"]["variants"]["90"] if f["face"] else f["feature"]
        expected.append(fill(body, fids))
        fids[f["name"]] = answers[body["name"]]
    assert sent[1:] == expected


def test_tokens_only_name_earlier_features():
    b = json.loads((GOLDEN / "plate.json").read_text())
    seen = set()
    for f in b["features"]:
        assert set(TOKEN.findall(json.dumps(f))) <= seen
        seen.add(f["name"])
    assert '{{fid:Plate sketch}}' in json.dumps(b["features"][1])


def test_face_sketch_variants_and_fallbacks():
    b = json.loads((GOLDEN / "face_sketches.json").read_text())
    face = next(f for f in b["features"] if f["face"])
    assert set(face["face"]["variants"]) == {"0", "90", "180", "270"} == set(face["face"]["variantsWithoutDims"])
    assert face["feature"] == face["face"]["variants"]["0"]
    assert np.allclose(face["face"]["fsgenX"], [1, 0, 0]) and np.allclose(face["face"]["fsgenY"], [0, 1, 0])
    v0, v90 = (face["face"]["variants"][k] for k in ("0", "90"))
    assert v0["entities"] != v90["entities"]  # turned geometry
    no_dims = face["face"]["variantsWithoutDims"]["0"]
    assert not any(c["constraintType"] == "DISTANCE" for c in no_dims["constraints"])
    odd = face["face"]["odd"]
    assert not any(c["constraintType"] in ("DISTANCE", "HORIZONTAL", "VERTICAL") for c in odd["constraints"])


def test_tree_variables_and_errors(tmp_path):
    b, notes = bundle_file(EXAMPLES / "plate.fs", "Plate", variables_mode="tree")
    assert b["variableStudio"] is None and notes == []
    assert [f["type"] for f in b["features"][:5]] == ["assignVariable"] * 5
    assert '{{fid:#width}}' not in json.dumps(b)  # variables are referenced by #name, not by feature id
    bad = tmp_path / "bad.fs"
    bad.write_text("FeatureScript 3083;\nexport function build(context is Context, id is Id) { extrude(context); }\n")
    with pytest.raises(BundleError, match="script error"):
        bundle_file(bad)
    tr = trace((EXAMPLES / "face_sketches.fs").read_text())
    with pytest.raises(BundleError, match="part face"):
        make_bundle(tr, "x")


def test_cli_writes_the_bundle(env):
    from fsgen.cli import main
    import sys
    sys.argv = ["fsgen", "studio", "bundle", str(EXAMPLES / "plate.fs"), "--name", "Plate"]
    with pytest.raises(SystemExit) as done:
        main()
    assert done.value.code in (0, None)
    b = json.loads(Path("out/bundle/plate.json").read_text())
    assert b["name"] == "Plate" and b["variableStudio"]["name"] == "Plate variables" and len(b["features"]) == 7


def test_picked_profiles_by_point_pass_through_push_and_bundle():
    """Local Shape's export picks some of a sketch's profiles with qContainsPoint over qSketchRegion."""
    src = (EXAMPLES / "plate.fs").read_text().replace(
        '"entities" : qSketchRegion(id + "Plate sketch"),',
        '"entities" : qUnion([qContainsPoint(qSketchRegion(id + "Plate sketch"), vector(0, 0, 0) * millimeter)]),')
    tr = trace(src)
    assert tr.ok, tr.error
    b = make_bundle(tr, "x")
    params = {p["parameterId"]: p for p in b["features"][1]["feature"]["parameters"]}
    q = params["entities"]["queries"][0]["queryString"]
    assert q == ('query=qUnion([qContainsPoint(qSketchRegion(makeId("{{fid:Plate sketch}}")), '
                 'vector(0.0, 0.0, 0.0) * millimeter)]);')
