// In-memory stand-in for the parts of Onshape's REST API the app uses. Mirrors fsgen's fake server idea:
// it checks what is sent and answers like Onshape, without any network.
export class FakeOnshape {
  constructor({ faceX = {}, statuses = {}, volume_mm3 = null, errors = {} } = {}) {
    this.faceX = faceX; // face query substring -> measured x vector
    this.statuses = statuses; // feature name -> status for the first post (e.g. "WARNING", "ERROR")
    this.volume_mm3 = volume_mm3;
    this.errors = errors; // feature name -> getFeatureError text
    this.requests = [];
    this.features = []; // {featureId, name, body}
    this.variableStudios = [];
    this.n = 0;
  }

  _features(path) {
    const m = path.match(/^partstudios\/d\/(\w+)\/w\/(\w+)\/e\/(\w+)\/features(?:\/featureid\/(\w+))?$/);
    return m && { fid: m[4] };
  }

  async post(path, body, query) {
    this.requests.push({ method: "POST", path, body: structuredClone(body), query });
    const json = JSON.stringify(body);
    const f = this._features(path);
    if (f) {
      const feat = body.feature;
      const unresolved = json.match(/makeId\(\\"<([^"<>\\]+)>\\"\)|"<([^"<>]+)>"/);
      if (unresolved) throw new Error(`400: unresolved placeholder ${unresolved[0]}`);
      if (f.fid) {
        const old = this.features.find((x) => x.featureId === f.fid);
        if (!old) throw new Error("404 feature");
        if (feat.featureId !== f.fid) throw new Error("400 featureId mismatch");
        old.body = feat;
        old.status = "OK";
        return { feature: { ...feat }, featureState: { featureStatus: old.status } };
      }
      const featureId = `F${++this.n}x`;
      const status = this.statuses[feat.name] || "OK";
      this.features.push({ featureId, name: feat.name, body: feat, status });
      return { feature: { ...feat, featureId }, featureState: { featureStatus: status } };
    }
    if (/\/featurescript$/.test(path)) {
      const s = body.script;
      if (s.includes("evPlane")) {
        const key = Object.keys(this.faceX).find((k) => s.includes(k));
        if (!key) throw new Error("400 face not found");
        const x = this.faceX[key];
        return {
          result: {
            btType: "com.belmonttech.serialize.fsvalue.BTFSValueArray",
            value: x.map((v) => ({ btType: "com.belmonttech.serialize.fsvalue.BTFSValueNumber", value: v })),
          },
        };
      }
      if (s.includes("getFeatureError")) {
        const fid = s.match(/makeId\("(\w+)"\)/)[1];
        const name = (this.features.find((x) => x.featureId === fid) || {}).name;
        return { result: { btType: "com.belmonttech.serialize.fsvalue.BTFSValueString", value: this.errors[name] || "" } };
      }
      throw new Error("400 unknown script");
    }
    if (/\/variablestudio$/.test(path)) {
      const id = `${"a".repeat(23)}${this.variableStudios.length}`;
      this.variableStudios.push({ id, name: body.name, variables: null, referenced: false });
      return { id };
    }
    let m = path.match(/\/e\/(\w+)\/variables$/);
    if (m) {
      const vs = this.variableStudios.find((v) => v.id === m[1]);
      if (!vs) throw new Error("404 variable studio");
      vs.variables = body;
      return null;
    }
    if (/\/variablestudioreferences$/.test(path)) {
      const ref = body.references[0];
      if ("referenceDocumentId" in ref) throw new Error("500 (same-document reference with referenceDocumentId)");
      const vs = this.variableStudios.find((v) => v.id === ref.referenceElementId);
      if (!vs) throw new Error("404 variable studio");
      vs.referenced = true;
      return null;
    }
    throw new Error(`404 ${path}`);
  }

  async get(path, query) {
    this.requests.push({ method: "GET", path, query });
    if (/\/massproperties$/.test(path)) {
      if (this.volume_mm3 === null) throw new Error("404 no parts");
      if (!this.features.length) return { bodies: {} }; // an empty Part Studio
      return { bodies: { "-all-": { volume: [this.volume_mm3 / 1e9] }, JHD: { volume: [this.volume_mm3 / 1e9] } } };
    }
    if (path === "users/sessioninfo") return { id: "0".repeat(24), name: "Test Designer" };
    throw new Error(`404 ${path}`);
  }
}
