"""Who a server is: a key, a certificate it signed itself, and the code by which a client knows it. Only Python's own libraries, which cannot make certificates.

The code holds the beginning of the certificate's fingerprint and a secret. So the client knows that it speaks to the right computer before it says the secret,
and nobody between the two can listen or guess the code from what they said.
"""

import base64
import functools
import hashlib
import json
import os
import secrets
import ssl
import tempfile
from dataclasses import dataclass
from pathlib import Path

from ..bridge.pairing import ALPHABET

FINGERPRINT, SECRET = 10, 6  # letters of the code, almost 5 bits each
ROUNDS = 200_000  # about 0.1 s for us, and 2**17 times the work for somebody who guesses
P = 2**256 - 2**224 + 2**192 + 2**96 - 1  # the curve P-256
N = 0xFFFFFFFF00000000FFFFFFFFFFFFFFFFBCE6FAADA7179E84F3B9CAC2FC632551
G = (0x6B17D1F2E12C4247F8BCE6E563A440F277037D812DEB33A0F4A13945D898C296, 0x4FE342E2FE1A7F9B8EE7EB4A7C0F9E162BCE33576B315ECECBB6406837BF51F5)
CURVE, EC_KEY, SIGNATURE, NAME = (bytes.fromhex(h) for h in ("06082a8648ce3d030107", "06072a8648ce3d0201", "06082a8648ce3d040302", "0603550403"))


def _add(a, b):
    if a is None or b is None:
        return a or b
    if a[0] == b[0]:
        if (a[1] + b[1]) % P == 0:
            return None
        slope = (3 * a[0] * a[0] - 3) * pow(2 * a[1], -1, P)
    else:
        slope = (b[1] - a[1]) * pow(b[0] - a[0], -1, P)
    x = (slope * slope - a[0] - b[0]) % P
    return x, (slope * (a[0] - x) - a[1]) % P


def _times(k: int, point=G):
    out = None
    while k:
        if k & 1:
            out = _add(out, point)
        point, k = _add(point, point), k >> 1
    return out


def _der(tag: int, *parts: bytes) -> bytes:
    body = b"".join(parts)
    size = len(body)
    length = bytes([size]) if size < 128 else bytes([128 + (size.bit_length() + 7) // 8]) + size.to_bytes((size.bit_length() + 7) // 8, "big")
    return bytes([tag]) + length + body


def _number(n: int) -> bytes:
    return _der(2, n.to_bytes(n.bit_length() // 8 + 1, "big"))


def _pem(kind: str, der: bytes) -> str:
    text = base64.b64encode(der).decode()
    return "\n".join([f"-----BEGIN {kind}-----", *(text[i : i + 64] for i in range(0, len(text), 64)), f"-----END {kind}-----", ""])


def _make() -> tuple[str, bytes]:
    """A new key as PEM, and its certificate."""
    d = secrets.randbelow(N - 1) + 1
    x, y = _times(d)
    point = b"\0\4" + x.to_bytes(32, "big") + y.to_bytes(32, "big")
    how = _der(0x30, SIGNATURE)
    name = _der(0x30, _der(0x31, _der(0x30, NAME, _der(0x0C, b"EchoSub"))))
    times = _der(0x30, _der(0x18, b"20200101000000Z"), _der(0x18, b"21200101000000Z"))  # a computer's clock may be wrong
    body = _der(0x30, _der(0xA0, _number(2)), _number(secrets.randbits(120)), how, name, times, name, _der(0x30, _der(0x30, EC_KEY, CURVE), _der(3, point)))
    z, r, s = int.from_bytes(hashlib.sha256(body).digest(), "big"), 0, 0
    while not r or not s:
        k = secrets.randbelow(N - 1) + 1
        r = _times(k)[0] % N
        s = pow(k, -1, N) * (z + r * d) % N
    certificate = _der(0x30, body, how, _der(3, b"\0", _der(0x30, _number(r), _number(s))))
    key = _der(0x30, _number(1), _der(4, d.to_bytes(32, "big")), _der(0xA0, CURVE), _der(0xA1, _der(3, point)))
    return _pem("EC PRIVATE KEY", key), certificate


def fingerprint(certificate: bytes) -> str:
    """All of it, to be remembered by a client."""
    return hashlib.sha256(certificate).hexdigest()


@functools.lru_cache(maxsize=16)
def beginning(certificate: bytes) -> str:
    """The part of it that is in the code. Slow on purpose: whoever wants to pass for this computer has to try certificates until one has the same ten letters."""
    value, size = int.from_bytes(hashlib.pbkdf2_hmac("sha256", certificate, b"EchoSub", ROUNDS), "big"), len(ALPHABET)
    return "".join(ALPHABET[value // size**i % size] for i in range(FINGERPRINT))


def tidy(code: str) -> str:
    """As it was typed or copied: small letters, spaces and dashes do not matter. Empty if it is not a code."""
    code = "".join(c for c in code.upper() if c.isalnum())
    return code if len(code) == FINGERPRINT + SECRET and set(code) <= set(ALPHABET) else ""


def shown(code: str) -> str:
    return "-".join(code[i : i + 4] for i in range(0, len(code), 4))


@dataclass
class Identity:
    key: str
    certificate: bytes
    secret: str

    @property
    def code(self) -> str:
        return beginning(self.certificate) + self.secret

    def context(self) -> ssl.SSLContext:
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.minimum_version = ssl.TLSVersion.TLSv1_3
        with tempfile.TemporaryDirectory() as folder:  # Python reads keys only from files
            file = Path(folder) / "server.pem"
            with open(os.open(file, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600), "w") as f:
                f.write(self.key + _pem("CERTIFICATE", self.certificate))
            context.load_cert_chain(file)
        return context


def load(file: Path) -> Identity:
    """The identity of this computer; made at the first time, and again if the file is damaged."""
    try:
        kept = json.loads(file.read_text(encoding="utf-8"))
        identity = Identity(kept["key"], base64.b64decode(kept["certificate"]), kept["secret"])
        identity.context()
        if tidy(identity.code):
            return identity
    except (OSError, ValueError, KeyError, TypeError):
        pass
    return renew(file)


def renew(file: Path) -> Identity:
    """A new identity: no client that knew the old code gets in any more."""
    key, certificate = _make()
    identity = Identity(key, certificate, "".join(secrets.choice(ALPHABET) for _ in range(SECRET)))
    file.parent.mkdir(parents=True, exist_ok=True)
    new = file.with_suffix(".new")
    new.unlink(missing_ok=True)
    with open(os.open(new, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600), "w", encoding="utf-8") as f:
        json.dump({"key": identity.key, "certificate": base64.b64encode(certificate).decode(), "secret": identity.secret}, f)
    os.replace(new, file)
    return identity
