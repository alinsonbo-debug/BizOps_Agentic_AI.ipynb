"""Normalise the OCI API private key held in the OCI_CLI_KEY_CONTENT GitHub secret.

Fixes the common ways a key gets mangled when pasted into a web form:
  * the "OCI_API_KEY" marker line Oracle appends to downloaded keys,
  * Windows line endings, stray spaces, leading/trailing blank lines,
  * line breaks lost (whole key pasted as one line),
and fails with a clear message if a PUBLIC key (or something else) was pasted.

Reads RAW_KEY from the environment, masks every line, and exports the cleaned key as
OCI_CLI_KEY_CONTENT (via $GITHUB_ENV) for the following steps. Optionally writes it to a
file (argv[1]) for tools that need a key file (Terraform provider).

Also normalises RAW_FINGERPRINT (if set) -> OCI_CLI_FINGERPRINT: accepts upper case, a
leading "fingerprint=", spaces/dashes and missing colons.
`--fingerprint-only` prints the cleaned fingerprint (not a secret) and exits.
`--config` (with a key-file path) also writes ~/.oci/config for the OCI CLI / Terraform, using
OCI_CLI_USER, OCI_CLI_TENANCY and OCI_CLI_REGION from the environment.
"""
from __future__ import annotations

import os
import re
import sys
import textwrap
import uuid

PEM_RE = re.compile(r"-----BEGIN ([A-Z ]*PRIVATE KEY)-----(.*?)-----END \1-----", re.S)


def normalise(raw: str) -> str:
    raw = (raw or "").replace("\r", "").strip()
    if not raw:
        raise ValueError("OCI_CLI_KEY_CONTENT is empty - add the private key as a repository secret.")
    if "PUBLIC KEY" in raw:
        raise ValueError("OCI_CLI_KEY_CONTENT contains a PUBLIC key. Paste the PRIVATE key file instead "
                         "(the .pem you downloaded that is NOT named *public*).")
    m = PEM_RE.search(raw)
    if not m:
        raise ValueError("OCI_CLI_KEY_CONTENT is not a PEM private key: it must include the lines "
                         "'-----BEGIN PRIVATE KEY-----' and '-----END PRIVATE KEY-----'.")
    kind, body = m.group(1), m.group(2)
    b64 = re.sub(r"[^A-Za-z0-9+/=]", "", body)  # drops spaces/newlines; header lines like Proc-Type are not expected
    if len(b64) < 200:
        raise ValueError("OCI_CLI_KEY_CONTENT looks truncated - paste the whole private key file.")
    return f"-----BEGIN {kind}-----\n" + "\n".join(textwrap.wrap(b64, 64)) + f"\n-----END {kind}-----\n"


def normalise_fingerprint(raw: str) -> str:
    original = raw or ""
    s = original.strip().lower()
    s = re.sub(r"^fingerprint\s*[=:]\s*", "", s)
    s = re.sub(r"[\s\-\"']", "", s)
    hexs = s.replace(":", "")
    if re.fullmatch(r"[0-9a-f]{32}", hexs):
        return ":".join(hexs[i:i + 2] for i in range(0, 32, 2))
    if not original.strip():
        hint = "it is empty"
    elif original.strip().startswith("ocid1."):
        hint = "it contains an OCID, not a fingerprint"
    elif "BEGIN" in original or len(original) > 200:
        hint = "it contains (part of) the private key, not the fingerprint"
    else:
        hint = f"it is {len(original.strip())} characters long; a fingerprint is 47 (16 pairs like ab: separated by colons)"
    raise ValueError(f"OCI_CLI_FINGERPRINT is not a key fingerprint - {hint}. Copy it from "
                     "Oracle console > My profile > API keys.")


def main() -> int:
    if "--fingerprint-only" in sys.argv:
        try:
            print(normalise_fingerprint(os.environ.get("RAW_FINGERPRINT", "")))
            return 0
        except ValueError as e:
            print(f"::error title=OCI fingerprint::{e}", file=sys.stderr)
            return 1
    try:
        key = normalise(os.environ.get("RAW_KEY", ""))
        fp = normalise_fingerprint(os.environ["RAW_FINGERPRINT"]) if "RAW_FINGERPRINT" in os.environ else None
    except ValueError as e:
        print(f"::error title=OCI credentials::{e}")
        return 1
    gh_env = os.environ.get("GITHUB_ENV")
    for line in key.splitlines():
        if line and not line.startswith("-----"):
            print(f"::add-mask::{line}")
    if gh_env:
        delim = f"EOF_{uuid.uuid4().hex}"
        with open(gh_env, "a") as fh:
            fh.write(f"OCI_CLI_KEY_CONTENT<<{delim}\n{key}{delim}\n")
            if fp:
                fh.write(f"OCI_CLI_FINGERPRINT={fp}\n")
    paths = [a for a in sys.argv[1:] if not a.startswith("--")]
    if paths:
        path = os.path.expanduser(paths[0])
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w") as fh:
            fh.write(key)
        os.chmod(path, 0o600)
        if "--config" in sys.argv:
            cfg = os.path.expanduser("~/.oci/config")
            os.makedirs(os.path.dirname(cfg), exist_ok=True)
            with open(cfg, "w") as fh:
                fh.write("[DEFAULT]\n"
                         f"user={os.environ.get('OCI_CLI_USER', '').strip()}\n"
                         f"fingerprint={fp or os.environ.get('OCI_CLI_FINGERPRINT', '').strip()}\n"
                         f"tenancy={os.environ.get('OCI_CLI_TENANCY', '').strip()}\n"
                         f"region={os.environ.get('OCI_CLI_REGION', '').strip()}\n"
                         f"key_file={path}\n")
            os.chmod(cfg, 0o600)
    print("OCI private key normalised OK" + (f"; fingerprint normalised (ends ...{fp[-5:]})" if fp else ""))
    return 0


if __name__ == "__main__":
    sys.exit(main())
