"""Verify the OCI credentials held in GitHub secrets and explain any problem in plain English.

Oracle's GitHub actions retry and then hide the real error ("[object Object]"), so this
step runs first in the CD pipeline. It never prints secret values.

Checks, in order:
  1. formats   - user/tenancy/compartment OCIDs, fingerprint, region, private key
  2. key match - the fingerprint belongs to this private key (computed locally)
  3. sign-in   - an authenticated call to OCI Identity (catches wrong user/tenancy/key upload)
  4. access    - Object Storage namespace, the compartment, and listing container repositories
Env: OCI_CLI_USER, OCI_CLI_TENANCY, OCI_CLI_FINGERPRINT, OCI_CLI_REGION, OCI_CLI_KEY_CONTENT
     (already normalised by normalize_oci_key.py), OCI_COMPARTMENT_OCID (optional).
"""
from __future__ import annotations

import hashlib
import os
import re
import sys

OK, BAD = "✅", "❌"
problems: list[str] = []


def report(ok: bool, label: str, hint: str = "") -> bool:
    print(f"{OK if ok else BAD} {label}" + ("" if ok or not hint else f"\n     -> {hint}"))
    if not ok:
        problems.append(f"{label}: {hint}")
    return ok


def check_formats(env: dict) -> None:
    user, ten, fp = env.get("OCI_CLI_USER", ""), env.get("OCI_CLI_TENANCY", ""), env.get("OCI_CLI_FINGERPRINT", "")
    region, comp = env.get("OCI_CLI_REGION", ""), env.get("OCI_COMPARTMENT_OCID", "")
    report(user.startswith("ocid1.user."), "OCI_CLI_USER is a user OCID",
           "must start with 'ocid1.user.' (Oracle console > My profile > OCID > Copy)")
    report(ten.startswith("ocid1.tenancy."), "OCI_CLI_TENANCY is a tenancy OCID",
           "must start with 'ocid1.tenancy.' (profile icon > Tenancy > OCID > Copy)")
    report(bool(re.fullmatch(r"([0-9a-f]{2}:){15}[0-9a-f]{2}", fp.strip())), "OCI_CLI_FINGERPRINT format",
           "must look like 12:34:ab:... (16 pairs). Copy it from My profile > API keys, without 'fingerprint='")
    report(bool(re.fullmatch(r"[a-z]{2}-[a-z]+-\d", region.strip())), "OCI_CLI_REGION format",
           "must be a region identifier such as uk-london-1 (not 'UK South (London)')")
    if comp:
        report(comp.startswith(("ocid1.compartment.", "ocid1.tenancy.")), "OCI_COMPARTMENT_OCID format",
               "must start with 'ocid1.compartment.' or be your tenancy OCID ('ocid1.tenancy.')")
    for name in ("OCI_CLI_USER", "OCI_CLI_TENANCY", "OCI_CLI_FINGERPRINT", "OCI_CLI_REGION", "OCI_COMPARTMENT_OCID"):
        v = env.get(name, "")
        if v and v != v.strip():
            report(False, f"{name} has spaces or line breaks around it", "edit the secret and remove them")


def key_fingerprint(pem: str) -> str:
    from cryptography.hazmat.primitives import serialization
    key = serialization.load_pem_private_key(pem.encode(), None)
    der = key.public_key().public_bytes(serialization.Encoding.DER,
                                        serialization.PublicFormat.SubjectPublicKeyInfo)
    h = hashlib.md5(der).hexdigest()  # noqa: S324 - OCI defines API-key fingerprints as MD5 of the public key
    return ":".join(h[i:i + 2] for i in range(0, 32, 2))


def explain(e) -> str:
    status, code = getattr(e, "status", None), getattr(e, "code", "")
    if status == 401:
        return ("401 NotAuthenticated: Oracle rejected the signature. Check that OCI_CLI_USER is YOUR user OCID, "
                "OCI_CLI_TENANCY is the tenancy OCID, the API key is still listed under My profile > API keys, "
                "and that this key/fingerprint pair is the API key uploaded to that same user.")
    if status == 404:
        return (f"404 {code}: the resource does not exist OR your user has no permission for it. Check the OCID "
                "and that your user is an administrator or in the bizops-cicd group.")
    if status == 403:
        return f"403 {code}: permission denied - add a policy for your user/group (see docs/08 §8.4)."
    return f"{status} {code}: {str(getattr(e, 'message', e))[:200]}"


def export_registry_login(namespace: str, user_name: str, region: str) -> None:
    """Expose the OCIR registry + username to later steps (username contains the e-mail -> masked)."""
    username = f"{namespace}/{user_name}"
    try:  # OCIR addresses use the short region key (uk-london-1 -> lhr.ocir.io)
        import oci
        key = {v: k for k, v in oci.regions.REGIONS_SHORT_NAMES.items()}.get(region, region)
    except Exception:  # noqa: BLE001
        key = region
    print(f"::add-mask::{username}")
    print(f"::add-mask::{user_name}")
    gh_env = os.environ.get("GITHUB_ENV")
    if gh_env:
        with open(gh_env, "a") as fh:
            fh.write(f"OCIR_REGISTRY={key}.ocir.io\nOCIR_USERNAME={username}\nOCI_NAMESPACE={namespace}\n")
    report(True, "Container Registry login details prepared (username hidden in logs)")


def main() -> int:
    env = dict(os.environ)
    print("Checking OCI credentials from GitHub secrets (values are never printed)\n")
    check_formats(env)

    pem = env.get("OCI_CLI_KEY_CONTENT", "")
    try:
        computed = key_fingerprint(pem)
        report(computed == env.get("OCI_CLI_FINGERPRINT", "").strip(), "Fingerprint matches the private key",
               f"the private key's fingerprint ends in ...{computed[-5:]}, but OCI_CLI_FINGERPRINT ends in "
               f"...{env.get('OCI_CLI_FINGERPRINT', '').strip()[-5:]}. They must come from the SAME API key: use "
               "the fingerprint shown next to this key in Oracle console > My profile > API keys")
    except Exception as e:  # noqa: BLE001
        report(False, "Private key readable", f"{type(e).__name__} - re-paste the whole .pem private key file")

    if problems:
        print("\nFix the items above in GitHub > Settings > Secrets and variables > Actions, then re-run.")
        return 1

    import oci
    cfg = {"user": env["OCI_CLI_USER"].strip(), "tenancy": env["OCI_CLI_TENANCY"].strip(),
           "fingerprint": env["OCI_CLI_FINGERPRINT"].strip(), "region": env["OCI_CLI_REGION"].strip(),
           "key_content": pem}
    try:
        oci.config.validate_config(cfg)
    except Exception as e:  # noqa: BLE001
        report(False, "OCI SDK accepts the configuration", str(e)[:200])
        return 1

    identity = oci.identity.IdentityClient(cfg, retry_strategy=oci.retry.NoneRetryStrategy())
    try:
        user_name = identity.get_user(cfg["user"]).data.name
        report(True, "Signed in to Oracle Cloud (user found in this tenancy)")
    except oci.exceptions.ServiceError as e:
        report(False, "Signed in to Oracle Cloud", explain(e))
        return 1
    except Exception as e:  # noqa: BLE001 - network / region problems
        report(False, "Reached Oracle Cloud", f"{type(e).__name__}: is OCI_CLI_REGION your home region? {str(e)[:150]}")
        return 1

    try:
        ns = oci.object_storage.ObjectStorageClient(cfg).get_namespace().data
        report(True, f"Object Storage namespace found ({len(ns)} chars)")
        export_registry_login(ns, user_name, cfg["region"])
    except oci.exceptions.ServiceError as e:
        report(False, "Object Storage namespace", explain(e))

    comp = env.get("OCI_COMPARTMENT_OCID", "").strip()
    if comp:
        try:
            identity.get_compartment(comp)
            report(True, "Compartment found")
        except oci.exceptions.ServiceError as e:
            report(False, "Compartment found", explain(e))
        try:
            oci.artifacts.ArtifactsClient(cfg).list_container_repositories(compartment_id=comp, limit=1)
            report(True, "Allowed to use Container Registry in the compartment")
        except oci.exceptions.ServiceError as e:
            report(False, "Allowed to use Container Registry", explain(e))
    else:
        report(False, "OCI_COMPARTMENT_OCID is set", "add it (for this project, your tenancy OCID works)")

    if problems:
        print("\nFix the items above, then re-run the workflow.")
        return 1
    print("\nAll OCI credential checks passed.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
