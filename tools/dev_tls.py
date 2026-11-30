"""Dev-only TLS for `DEV_TLS=1 make dev` (B27c): a dev CA and a localhost cert it signs, in `tools/keys/`.

`tools/dev.sh` runs this with the switch on, then hands the leaf and its key to the gateway's uvicorn, so the
gateway serves `wss://localhost:8001/v1/live`. A client trusts the CA cert (`dev_tls_ca.pem`: drop-frontend's
`NODE_EXTRA_CA_CERTS`, a simulator). Nothing is ever installed in a system trust store.

- `dev_tls_ca.pem` / `dev_tls_ca_key.pem`: the CA, `CA:true, pathlen:0`, EKU `serverAuth` only, and name
  constraints that permit only `localhost` (and names under it), `127.0.0.1` and `::1`. So a leaked dev CA key
  can't vouch for another TLS server, nor sign mail or client certs, in clients that apply a root's name
  constraints and EKU (OpenSSL, Node; RFC 5280 leaves a trust anchor's constraints to the client). 365 days.
- `dev_tls_localhost.pem` / `dev_tls_localhost_key.pem`: the leaf, SANs exactly `localhost`, `127.0.0.1` and
  `::1`, `serverAuth`, signed by the CA. 30 days.

Idempotent: a pair is kept while it loads, its key matches, its key file has no group or other bits and more
than 7 days are left (the leaf also needs its three names and the current CA's signature); else it is made
again, and a new CA means a new leaf. Keys are written 0600. It prints paths, never a key's content (CLAUDE.md
rule 11). Never used outside dev: `tools/keys/` is gitignored and dockerignored, and staging and production
take their TLS from their own load balancer (`LIVE_WS_URL` must be an explicit `wss://` there:
`app.shared.config`).

    uv run --frozen python -m tools.dev_tls [--dir DIR]
"""

from __future__ import annotations

import argparse
import ipaddress
import os
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Final

from cryptography import x509
from cryptography.exceptions import InvalidSignature, UnsupportedAlgorithm
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID

from tools.dev_keys import KEYS_DIR

CA_CERT: Final = "dev_tls_ca.pem"
CA_KEY: Final = "dev_tls_ca_key.pem"
LEAF_CERT: Final = "dev_tls_localhost.pem"
LEAF_KEY: Final = "dev_tls_localhost_key.pem"
HOSTS: Final = ("localhost", "127.0.0.1", "::1")
NAMES: Final[frozenset[x509.GeneralName]] = frozenset(
    {
        x509.DNSName("localhost"),
        x509.IPAddress(ipaddress.ip_address("127.0.0.1")),
        x509.IPAddress(ipaddress.ip_address("::1")),
    }
)
PERMITTED: Final[tuple[x509.GeneralName, ...]] = (
    x509.DNSName("localhost"),
    x509.IPAddress(ipaddress.ip_network("127.0.0.1/32")),
    x509.IPAddress(ipaddress.ip_network("::1/128")),
)
CA_DAYS: Final = 365
LEAF_DAYS: Final = 30
RENEW_BEFORE: Final = timedelta(days=7)
BACKDATE: Final = timedelta(hours=1)  # a clock a little behind still accepts a cert made just now


@dataclass(frozen=True)
class TlsFiles:
    ca_cert: Path
    ca_key: Path
    leaf_cert: Path
    leaf_key: Path

    @classmethod
    def in_dir(cls, directory: Path) -> TlsFiles:
        return cls(directory / CA_CERT, directory / CA_KEY, directory / LEAF_CERT, directory / LEAF_KEY)


Pair = tuple[x509.Certificate, ec.EllipticCurvePrivateKey]


def _spki(key: ec.EllipticCurvePublicKey) -> bytes:
    return key.public_bytes(serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo)


def owner_only(path: Path) -> bool:
    """The file has no group or other permission bits (0600, or 0400)."""
    return path.stat().st_mode & 0o077 == 0


def load_pair(cert_path: Path, key_path: Path) -> Pair | None:
    """The cert and its EC key, or None when either is missing or broken, the key file isn't owner-only, or
    the key isn't the cert's. Nothing read is ever printed."""
    try:
        if not owner_only(key_path):
            return None
        cert = x509.load_pem_x509_certificate(cert_path.read_bytes())
        key = serialization.load_pem_private_key(key_path.read_bytes(), password=None)
        public = cert.public_key()
        cert.extensions  # noqa: B018  # parsed here: a duplicate or broken extension raises now, not later
    except (OSError, ValueError, TypeError, UnsupportedAlgorithm):
        return None
    if not isinstance(key, ec.EllipticCurvePrivateKey) or not isinstance(public, ec.EllipticCurvePublicKey):
        return None
    return (cert, key) if _spki(public) == _spki(key.public_key()) else None


def fresh(cert: x509.Certificate, now: datetime) -> bool:
    return cert.not_valid_before_utc <= now and cert.not_valid_after_utc - now > RENEW_BEFORE


def _extension[T: x509.ExtensionType](cert: x509.Certificate, kind: type[T]) -> T | None:
    try:
        return cert.extensions.get_extension_for_class(kind).value
    except (x509.ExtensionNotFound, ValueError):
        return None


def is_our_ca(cert: x509.Certificate) -> bool:
    basic = _extension(cert, x509.BasicConstraints)
    constraints = _extension(cert, x509.NameConstraints)
    usage = _extension(cert, x509.ExtendedKeyUsage)
    return (
        basic is not None
        and basic.ca
        and basic.path_length == 0
        and usage is not None
        and list(usage) == [ExtendedKeyUsageOID.SERVER_AUTH]
        and constraints is not None
        and set(constraints.permitted_subtrees or ()) == set(PERMITTED)
        and not constraints.excluded_subtrees
    )


def signed_by(cert: x509.Certificate, ca: x509.Certificate) -> bool:
    try:
        cert.verify_directly_issued_by(ca)
    except (ValueError, TypeError, InvalidSignature):
        return False
    return True


def is_our_leaf(cert: x509.Certificate, ca: x509.Certificate) -> bool:
    basic = _extension(cert, x509.BasicConstraints)
    names = _extension(cert, x509.SubjectAlternativeName)
    return (
        basic is not None
        and not basic.ca
        and names is not None
        and frozenset(names) == NAMES
        and signed_by(cert, ca)
    )


def _write_key(path: Path, key: ec.EllipticCurvePrivateKey) -> None:
    """0600 from the start: the old file goes first, so its mode can't carry over (`O_EXCL`: no symlink
    followed)."""
    pem = key.private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()
    )
    path.unlink(missing_ok=True)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "wb") as fh:
        fh.write(pem)


def _write_cert(path: Path, cert: x509.Certificate) -> None:
    """As `_write_key`, 0644: public, but no symlink followed."""
    path.unlink(missing_ok=True)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o644)
    with os.fdopen(fd, "wb") as fh:
        fh.write(cert.public_bytes(serialization.Encoding.PEM))


def _builder(
    subject: x509.Name, issuer: x509.Name, key: ec.EllipticCurvePrivateKey, now: datetime, days: int
) -> x509.CertificateBuilder:
    return (
        x509.CertificateBuilder()
        .subject_name(subject)
        .issuer_name(issuer)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - BACKDATE)
        .not_valid_after(now + timedelta(days=days))
        .add_extension(x509.SubjectKeyIdentifier.from_public_key(key.public_key()), critical=False)
    )


def issue_ca(now: datetime) -> Pair:
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "DROP dev CA (localhost only)")])
    cert = (
        _builder(name, name, key, now, CA_DAYS)
        .add_extension(x509.BasicConstraints(ca=True, path_length=0), critical=True)
        .add_extension(
            x509.KeyUsage(
                digital_signature=False,
                content_commitment=False,
                key_encipherment=False,
                data_encipherment=False,
                key_agreement=False,
                key_cert_sign=True,
                crl_sign=True,
                encipher_only=False,
                decipher_only=False,
            ),
            critical=True,
        )
        .add_extension(
            x509.NameConstraints(permitted_subtrees=list(PERMITTED), excluded_subtrees=None), critical=True
        )
        # security review MAJOR 1: name constraints list DNS and IP only, so without this a leaked key could
        # still sign S/MIME, client-auth or code-signing certs that a client trusting the CA would accept
        .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]), critical=False)
        .sign(key, hashes.SHA256())
    )
    return cert, key


def issue_leaf(ca: Pair, now: datetime, names: frozenset[x509.GeneralName] = NAMES) -> Pair:
    """A server cert for `names`, signed by `ca` (tests pass other names to see them refused)."""
    ca_cert, ca_key = ca
    key = ec.generate_private_key(ec.SECP256R1())
    subject = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "localhost")])
    order = sorted(names, key=lambda n: (type(n).__name__, str(n.value)))
    cert = (
        _builder(subject, ca_cert.subject, key, now, LEAF_DAYS)
        .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
        .add_extension(
            x509.KeyUsage(
                digital_signature=True,
                content_commitment=False,
                key_encipherment=False,
                data_encipherment=False,
                key_agreement=False,
                key_cert_sign=False,
                crl_sign=False,
                encipher_only=False,
                decipher_only=False,
            ),
            critical=True,
        )
        .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]), critical=False)
        .add_extension(x509.SubjectAlternativeName(order), critical=False)
        .add_extension(
            x509.AuthorityKeyIdentifier.from_issuer_public_key(ca_key.public_key()), critical=False
        )
        .sign(ca_key, hashes.SHA256())
    )
    return cert, key


def ensure_tls(directory: Path = KEYS_DIR, *, now: datetime) -> list[Path]:
    """Make whatever isn't fit to keep. Returns the files written (empty when all four are kept)."""
    directory.mkdir(parents=True, exist_ok=True)
    files = TlsFiles.in_dir(directory)
    written: list[Path] = []
    ca = load_pair(files.ca_cert, files.ca_key)
    if ca is None or not is_our_ca(ca[0]) or not fresh(ca[0], now):
        ca = issue_ca(now)
        _write_key(files.ca_key, ca[1])
        _write_cert(files.ca_cert, ca[0])
        written += [files.ca_key, files.ca_cert]
    leaf = None if written else load_pair(files.leaf_cert, files.leaf_key)
    if leaf is None or not is_our_leaf(leaf[0], ca[0]) or not fresh(leaf[0], now):
        cert, key = issue_leaf(ca, now)
        _write_key(files.leaf_key, key)
        _write_cert(files.leaf_cert, cert)
        written += [files.leaf_key, files.leaf_cert]
    return written


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--dir", type=Path, default=KEYS_DIR)
    directory: Path = parser.parse_args(argv).dir.resolve()
    files = TlsFiles.in_dir(directory)
    written = ensure_tls(directory, now=datetime.now(UTC))
    what = (
        "made a new CA and leaf (trust the new CA cert)"
        if files.ca_cert in written
        else "made a new leaf, same CA"
        if written
        else "kept the CA and leaf"
    )
    until = x509.load_pem_x509_certificate(files.leaf_cert.read_bytes()).not_valid_after_utc
    print(f"dev TLS: {what}; the leaf is good until {until:%Y-%m-%d}")
    print(f"dev TLS: CA cert (trust this one) {files.ca_cert}")
    print(f"dev TLS: leaf cert {files.leaf_cert}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
