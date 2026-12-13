"""Normalise the OCI API private key held in the OCI_CLI_KEY_CONTENT GitHub secret.

Fixes the common ways a key gets mangled when pasted into a web form:
  * the "OCI_API_KEY" marker line Oracle appends to downloaded keys,
  * Windows line endings, stray spaces, leading/trailing blank lines,
  * line breaks lost (whole key pasted as one line),
and fails with a clear message if a PUBLIC key (or something else) was pasted.

Reads RAW_KEY from the environment, masks every line, and exports the cleaned key as
OCI_CLI_KEY_CONTENT (via $GITHUB_ENV) for the following steps. Optionally writes it to a
file (argv[1]) for tools that need a key file (Terraform provider).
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


def main() -> int:
    try:
        key = normalise(os.environ.get("RAW_KEY", ""))
    except ValueError as e:
        print(f"::error title=OCI private key::{e}")
        return 1
    gh_env = os.environ.get("GITHUB_ENV")
    for line in key.splitlines():
        if line and not line.startswith("-----"):
            print(f"::add-mask::{line}")
    if gh_env:
        delim = f"EOF_{uuid.uuid4().hex}"
        with open(gh_env, "a") as fh:
            fh.write(f"OCI_CLI_KEY_CONTENT<<{delim}\n{key}{delim}\n")
    if len(sys.argv) > 1:
        path = os.path.expanduser(sys.argv[1])
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w") as fh:
            fh.write(key)
        os.chmod(path, 0o600)
    print("OCI private key normalised OK")
    return 0


if __name__ == "__main__":
    sys.exit(main())
