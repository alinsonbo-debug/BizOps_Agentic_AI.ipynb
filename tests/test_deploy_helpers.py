"""Deployment helper: OCI private-key normalisation used by the GitHub Actions workflows."""
import sys
from pathlib import Path

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
from normalize_oci_key import normalise, normalise_fingerprint  # noqa: E402


@pytest.fixture(scope="module")
def keys():
    k = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    priv = k.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                           serialization.NoEncryption()).decode()
    pub = k.public_key().public_bytes(serialization.Encoding.PEM,
                                      serialization.PublicFormat.SubjectPublicKeyInfo).decode()
    return priv, pub


@pytest.mark.parametrize("mangle", [
    lambda k: k,
    lambda k: k + "OCI_API_KEY\n",          # marker Oracle appends to downloaded keys
    lambda k: k.replace("\n", "\r\n"),      # Windows line endings
    lambda k: k.replace("\n", " "),         # line breaks turned into spaces by a web form
    lambda k: k.replace("\n", ""),          # line breaks lost entirely
    lambda k: "\n  " + k.replace("\n", "\n  ") + "\n\n",
])
def test_repairs_pasted_keys(keys, mangle):
    fixed = normalise(mangle(keys[0]))
    serialization.load_pem_private_key(fixed.encode(), None)  # parses -> usable by OCI SDK/CLI


@pytest.mark.parametrize("bad,msg", [
    ("", "empty"),
    ("ocid1.user.oc1..aaaa", "not a PEM private key"),
])
def test_rejects_invalid(bad, msg):
    with pytest.raises(ValueError, match=msg):
        normalise(bad)


def test_rejects_public_key(keys):
    with pytest.raises(ValueError, match="PUBLIC key"):
        normalise(keys[1])


FP = "dc:15:bc:3a:eb:be:b9:24:c5:c8:91:fe:b0:17:aa:7d"


@pytest.mark.parametrize("raw", [FP, FP.upper(), f"fingerprint={FP}", f"  {FP}\n", FP.replace(":", ""),
                                 FP.replace(":", " "), f'"{FP}"'])
def test_fingerprint_repaired(raw):
    assert normalise_fingerprint(raw) == FP


@pytest.mark.parametrize("raw,msg", [("", "empty"), ("ocid1.user.oc1..aaaa", "OCID"),
                                     ("-----BEGIN PRIVATE KEY-----", "private key"), ("12:34", "characters long")])
def test_fingerprint_rejected_with_reason(raw, msg):
    with pytest.raises(ValueError, match=msg):
        normalise_fingerprint(raw)
