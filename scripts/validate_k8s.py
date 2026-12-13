"""Offline validation of the Kustomize tree (used locally; CI additionally runs
`kubectl kustomize` + kubeconform). Emulates the Kustomize features this repo uses:
resources, namespace, labels, JSON6902 patches, configMapGenerator (+merge), images.
Every rendered object is validated against the official Kubernetes OpenAPI schema."""
from __future__ import annotations

import copy
import hashlib
import json
import sys
from pathlib import Path

import jsonpatch
import kubernetes_validate
import yaml

ROOT = Path(__file__).resolve().parent.parent / "deploy" / "k8s"
K8S_VERSION = "1.33.0"


def read_env(p: Path) -> dict:
    out = {}
    for line in p.read_text().splitlines():
        line = line.strip()
        if line and not line.startswith("#"):
            k, _, v = line.partition("=")
            out[k] = v
    return out


def render(dir_: Path) -> list[dict]:
    k = yaml.safe_load((dir_ / "kustomization.yaml").read_text())
    objs: list[dict] = []
    generated: dict[str, dict] = {}
    for r in k.get("resources", []):
        p = (dir_ / r).resolve()
        if p.is_dir():
            sub = render(p)
            objs += sub
        else:
            objs += [o for o in yaml.safe_load_all(p.read_text()) if o]
    for g in k.get("configMapGenerator", []):
        data = {}
        for e in g.get("envs", []):
            data.update(read_env(dir_ / e))
        existing = next((o for o in objs if o["kind"] == "ConfigMap" and o["metadata"].get("x-generated") == g["name"]), None)
        if g.get("behavior") == "merge":
            assert existing, f"merge into missing configMapGenerator {g['name']} in {dir_}"
            existing["data"].update(data)
        else:
            objs.append({"apiVersion": "v1", "kind": "ConfigMap",
                         "metadata": {"name": g["name"], "x-generated": g["name"]}, "data": data})
    for p in k.get("patches", []):
        t = p["target"]
        matches = [o for o in objs if o["kind"] == t["kind"] and o["metadata"]["name"] == t["name"]]
        assert matches, f"patch target {t} not found in {dir_}"
        ops = yaml.safe_load(p["patch"])
        for o in matches:
            o.update(jsonpatch.apply_patch(o, ops))
    ns = k.get("namespace")
    for o in objs:
        if ns and o["kind"] != "Namespace":
            o["metadata"]["namespace"] = ns
        for lp in k.get("labels", []):
            o["metadata"].setdefault("labels", {}).update(lp["pairs"])
    for img in k.get("images", []):
        for o in objs:
            for c in _containers(o):
                if c["image"].split(":")[0] == img["name"]:
                    c["image"] = f"{img.get('newName', img['name'])}:{img.get('newTag', 'latest')}"
    return objs


def _containers(o: dict) -> list[dict]:
    spec = o.get("spec", {})
    for path in (("template", "spec"), ("jobTemplate", "spec", "template", "spec")):
        s = spec
        for key in path:
            s = s.get(key, {}) if isinstance(s, dict) else {}
        if s.get("containers"):
            return s["containers"]
    return []


def finalize(objs: list[dict]) -> list[dict]:
    out = []
    for o in copy.deepcopy(objs):
        if o["metadata"].pop("x-generated", None):
            h = hashlib.sha256(json.dumps(o["data"], sort_keys=True).encode()).hexdigest()[:10]
            o["metadata"]["name"] += f"-{h}"
        out.append(o)
    return out


def check_overlay(name: str) -> int:
    objs = finalize(render(ROOT / "overlays" / name))
    errors = 0
    for o in objs:
        try:
            kubernetes_validate.validate(o, K8S_VERSION, strict=True)
        except Exception as e:  # noqa: BLE001
            errors += 1
            print(f"  INVALID {o['kind']}/{o['metadata']['name']}: {str(e)[:300]}")
    # policy checks for the restricted Pod Security Standard + our conventions
    for o in objs:
        for c in _containers(o):
            sc = c.get("securityContext", {})
            if not (sc.get("allowPrivilegeEscalation") is False and sc.get("readOnlyRootFilesystem")
                    and sc.get("capabilities", {}).get("drop") == ["ALL"]):
                errors += 1
                print(f"  POLICY {o['kind']}/{o['metadata']['name']}: container {c['name']} not hardened")
            if "resources" not in c:
                errors += 1
                print(f"  POLICY {o['kind']}/{o['metadata']['name']}: no resource requests/limits")
    kinds = sorted(f"{o['kind']}/{o['metadata']['name']}" for o in objs)
    print(f"{name}: {len(objs)} objects -> {', '.join(kinds)}")
    return errors


if __name__ == "__main__":
    total = sum(check_overlay(n) for n in ("free", "staging", "production"))
    print("OK" if not total else f"{total} problem(s)")
    sys.exit(1 if total else 0)
