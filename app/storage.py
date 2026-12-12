"""Report archive on OCI Object Storage (local folder fallback).

On OKE the pod authenticates with **OKE Workload Identity** (no keys in the cluster):
an IAM policy grants the ``bizops-api`` service account in the ``bizops`` namespace
permission to write objects to the archive bucket only. Other auth modes are provided for
VMs (instance principal) and developer laptops (``~/.oci/config``).
"""
from __future__ import annotations

import json
from pathlib import Path

from . import config
from .guardrails import identity
from .tools import governed


def _client():
    import oci  # imported lazily: only needed when a bucket is configured
    mode = config.OCI_AUTH
    if mode == "workload_identity":
        signer = oci.auth.signers.get_oke_workload_identity_resource_principal_signer()
        return oci.object_storage.ObjectStorageClient(config={}, signer=signer)
    if mode == "instance_principal":
        signer = oci.auth.signers.InstancePrincipalsSecurityTokenSigner()
        return oci.object_storage.ObjectStorageClient(config={}, signer=signer)
    return oci.object_storage.ObjectStorageClient(oci.config.from_file())


@governed("archive_report")
def archive_report(report_id: int, period_end: str, markdown: str, kpis: dict) -> str:
    identity.authorize("write:reports")
    base = f"{config.OCI_PREFIX}/{period_end}/report-{report_id}"
    objects = {f"{base}.md": (markdown.encode(), "text/markdown"),
               f"{base}.kpis.json": (json.dumps(kpis, indent=2, default=str).encode(), "application/json")}
    if config.OCI_BUCKET:
        client = _client()
        ns = config.OCI_NAMESPACE or client.get_namespace().data
        for name, (body, ctype) in objects.items():
            client.put_object(ns, config.OCI_BUCKET, name, body, content_type=ctype)
        return f"oci://{config.OCI_BUCKET}@{ns}/{base}.md"
    root = Path(config.ARCHIVE_DIR)
    for name, (body, _) in objects.items():
        f = root / name
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_bytes(body)
    return (root / f"{base}.md").resolve().as_uri()
