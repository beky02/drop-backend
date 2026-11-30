"""B27c: `DEV_TLS=1 make dev`'s dev CA and localhost leaf (`tools/dev_tls.py`).

The instants are fixed (`NOW`): no test here reads the clock (B13a). The handshake runs in memory
(`ssl.MemoryBIO`): no socket, no server, no wait. OpenSSL checks a cert's dates against this machine's clock,
so the handshake's certs come from `dev_tls.main`, which reads it in `tools/` and backdates by an hour:
nothing to race.
"""

from __future__ import annotations

import ipaddress
import shutil
import ssl
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec, rsa
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID

from tools import dev_tls
from tools.dev_tls import TlsFiles, ensure_tls

NOW = datetime(2026, 12, 1, 9, 0, tzinfo=UTC)


def _cert(path: Path) -> x509.Certificate:
    return x509.load_pem_x509_certificate(path.read_bytes())


def _bytes(files: TlsFiles) -> dict[str, bytes]:
    return {path.name: path.read_bytes() for path in vars(files).values()}


@pytest.fixture
def made(tmp_path: Path) -> TlsFiles:
    written = ensure_tls(tmp_path, now=NOW)
    files = TlsFiles.in_dir(tmp_path)
    assert sorted(written) == sorted(vars(files).values())
    return files


def test_ca_is_a_localhost_only_ca(made: TlsFiles) -> None:
    ca = _cert(made.ca_cert)
    basic = ca.extensions.get_extension_for_class(x509.BasicConstraints)
    assert basic.critical and basic.value.ca and basic.value.path_length == 0
    usage = ca.extensions.get_extension_for_class(x509.KeyUsage)
    assert usage.critical and usage.value.key_cert_sign and not usage.value.digital_signature
    constraints = ca.extensions.get_extension_for_class(x509.NameConstraints)
    assert constraints.critical
    assert set(constraints.value.permitted_subtrees or ()) == {
        x509.DNSName("localhost"),
        x509.IPAddress(ipaddress.ip_network("127.0.0.1/32")),
        x509.IPAddress(ipaddress.ip_network("::1/128")),
    }
    assert constraints.value.excluded_subtrees is None
    eku = ca.extensions.get_extension_for_class(x509.ExtendedKeyUsage).value  # security review MAJOR 1
    assert list(eku) == [ExtendedKeyUsageOID.SERVER_AUTH]
    assert ca.not_valid_after_utc - ca.not_valid_before_utc >= timedelta(days=365)


def test_leaf_names_exactly_localhost_and_loopback(made: TlsFiles) -> None:
    names = _cert(made.leaf_cert).extensions.get_extension_for_class(x509.SubjectAlternativeName).value
    assert names.get_values_for_type(x509.DNSName) == ["localhost"]
    assert sorted(map(str, names.get_values_for_type(x509.IPAddress))) == ["127.0.0.1", "::1"]
    assert len(list(names)) == 3


def test_leaf_is_a_server_cert_signed_by_the_ca(made: TlsFiles) -> None:
    ca, leaf = _cert(made.ca_cert), _cert(made.leaf_cert)
    leaf.verify_directly_issued_by(ca)  # raises if the CA didn't sign it
    basic = leaf.extensions.get_extension_for_class(x509.BasicConstraints)
    assert basic.critical and not basic.value.ca
    assert list(leaf.extensions.get_extension_for_class(x509.ExtendedKeyUsage).value) == [
        ExtendedKeyUsageOID.SERVER_AUTH
    ]
    assert leaf.not_valid_after_utc == NOW + timedelta(days=30)


def test_keys_are_owner_only(made: TlsFiles) -> None:
    assert made.ca_key.stat().st_mode & 0o777 == 0o600
    assert made.leaf_key.stat().st_mode & 0o777 == 0o600


@pytest.mark.parametrize("which", ["ca_key", "leaf_key"])
def test_a_wider_key_is_replaced_owner_only(made: TlsFiles, which: str) -> None:
    key: Path = getattr(made, which)
    old = key.read_bytes()
    key.chmod(0o644)
    ensure_tls(key.parent, now=NOW)
    assert key.stat().st_mode & 0o777 == 0o600
    assert key.read_bytes() != old  # a key that others could read is made again, not just narrowed


def test_second_run_keeps_every_file(made: TlsFiles) -> None:
    before = _bytes(made)
    assert ensure_tls(made.ca_cert.parent, now=NOW + timedelta(days=20)) == []
    assert _bytes(made) == before


@pytest.mark.parametrize("later", [timedelta(days=24), timedelta(days=31)], ids=["6-days-left", "expired"])
def test_expired_or_near_expiry_leaf_is_remade_by_the_same_ca(made: TlsFiles, later: timedelta) -> None:
    before = _bytes(made)
    written = ensure_tls(made.ca_cert.parent, now=NOW + later)
    assert sorted(written) == sorted([made.leaf_cert, made.leaf_key])
    assert made.ca_cert.read_bytes() == before[made.ca_cert.name]
    assert made.ca_key.read_bytes() == before[made.ca_key.name]
    _cert(made.leaf_cert).verify_directly_issued_by(_cert(made.ca_cert))
    assert dev_tls.fresh(_cert(made.leaf_cert), NOW + later)


def test_leaf_with_other_names_is_remade(made: TlsFiles) -> None:
    ca = dev_tls.load_pair(made.ca_cert, made.ca_key)
    assert ca is not None
    cert, key = dev_tls.issue_leaf(ca, NOW, frozenset({x509.DNSName("localhost")}))
    dev_tls._write_cert(made.leaf_cert, cert)
    dev_tls._write_key(made.leaf_key, key)
    assert sorted(ensure_tls(made.ca_cert.parent, now=NOW)) == sorted([made.leaf_cert, made.leaf_key])
    assert dev_tls.is_our_leaf(_cert(made.leaf_cert), ca[0])


def test_leaf_from_another_ca_is_remade(made: TlsFiles, tmp_path_factory: pytest.TempPathFactory) -> None:
    other = TlsFiles.in_dir(tmp_path_factory.mktemp("other"))
    ensure_tls(other.ca_cert.parent, now=NOW)
    shutil.copy2(other.leaf_cert, made.leaf_cert)
    shutil.copy2(other.leaf_key, made.leaf_key)
    assert sorted(ensure_tls(made.ca_cert.parent, now=NOW)) == sorted([made.leaf_cert, made.leaf_key])
    _cert(made.leaf_cert).verify_directly_issued_by(_cert(made.ca_cert))


@pytest.mark.parametrize(
    "later", [timedelta(days=360), timedelta(days=-1)], ids=["ca-5-days-left", "clock-behind-the-files"]
)
def test_unfit_ca_remakes_both(made: TlsFiles, later: timedelta) -> None:
    before = _bytes(made)
    assert sorted(ensure_tls(made.ca_cert.parent, now=NOW + later)) == sorted(vars(made).values())
    assert all(before[name] != data for name, data in _bytes(made).items())
    _cert(made.leaf_cert).verify_directly_issued_by(_cert(made.ca_cert))


@pytest.mark.parametrize(
    ("broken", "remade"),
    [
        ("leaf_cert", ["leaf_cert", "leaf_key"]),
        ("leaf_key", ["leaf_cert", "leaf_key"]),
        ("ca_cert", ["ca_cert", "ca_key", "leaf_cert", "leaf_key"]),
        ("ca_key", ["ca_cert", "ca_key", "leaf_cert", "leaf_key"]),
    ],
)
def test_broken_file_is_remade(made: TlsFiles, broken: str, remade: list[str]) -> None:
    path: Path = getattr(made, broken)
    path.write_bytes(b"not a pem")  # keeps its 0600 for a key
    written = ensure_tls(made.ca_cert.parent, now=NOW)
    assert sorted(written) == sorted(getattr(made, name) for name in remade)


def _old_shape_ca(now: datetime) -> dev_tls.Pair:
    """A CA as this task's first commit made it: no EKU."""
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "old dev CA")])
    cert = (
        dev_tls._builder(name, name, key, now, 365)
        .add_extension(x509.BasicConstraints(ca=True, path_length=0), critical=True)
        .add_extension(
            x509.NameConstraints(permitted_subtrees=list(dev_tls.PERMITTED), excluded_subtrees=None),
            critical=True,
        )
        .sign(key, hashes.SHA256())
    )
    return cert, key


def test_ca_without_the_eku_is_remade(made: TlsFiles) -> None:
    cert, key = _old_shape_ca(NOW)
    dev_tls._write_cert(made.ca_cert, cert)
    dev_tls._write_key(made.ca_key, key)
    assert sorted(ensure_tls(made.ca_cert.parent, now=NOW)) == sorted(vars(made).values())
    assert dev_tls.is_our_ca(_cert(made.ca_cert))


def test_rsa_pair_is_remade(made: TlsFiles) -> None:
    """Not our key type (security review NIT 5: an odd pair is made again, never a traceback)."""
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "localhost")])
    builder = x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key())
    cert = (
        builder.serial_number(1)
        .not_valid_before(NOW - timedelta(days=1))
        .not_valid_after(NOW + timedelta(days=30))
        .sign(key, hashes.SHA256())
    )
    dev_tls._write_cert(made.leaf_cert, cert)
    made.leaf_key.unlink()
    pem = key.private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()
    )
    made.leaf_key.write_bytes(pem)
    made.leaf_key.chmod(0o600)
    assert sorted(ensure_tls(made.ca_cert.parent, now=NOW)) == sorted([made.leaf_cert, made.leaf_key])


def test_output_names_paths_never_key_content(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert dev_tls.main(["--dir", str(tmp_path)]) == 0
    captured = capsys.readouterr()
    first = captured.out + captured.err
    assert dev_tls.main(["--dir", str(tmp_path)]) == 0
    captured = capsys.readouterr()
    second = captured.out + captured.err
    files = TlsFiles.in_dir(tmp_path.resolve())
    assert "made a new CA and leaf" in first and "kept the CA and leaf" in second
    for out in (first, second):
        assert f"CA cert (trust this one) {files.ca_cert}" in out
        assert f"leaf cert {files.leaf_cert}" in out
        assert "-----BEGIN" not in out
        for key in (files.ca_key, files.leaf_key):
            for line in key.read_text(encoding="utf-8").splitlines()[1:-1]:
                assert line not in out


def _handshake(files: TlsFiles, hostname: str, client_cert: tuple[Path, Path] | None = None) -> None:
    """A strict client that trusts only the dev CA, against a server holding the leaf, in memory. With
    `client_cert`, the server asks for a client cert and trusts the dev CA for it (mutual TLS)."""
    server_ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    server_ctx.load_cert_chain(files.leaf_cert, files.leaf_key)
    client_ctx = ssl.create_default_context(cafile=files.ca_cert)  # only this CA, not the system's
    client_ctx.verify_flags |= ssl.VERIFY_X509_STRICT
    if client_cert is not None:
        server_ctx.verify_mode = ssl.CERT_REQUIRED
        server_ctx.load_verify_locations(cafile=files.ca_cert)
        client_ctx.load_cert_chain(*client_cert)
    to_server, to_client = ssl.MemoryBIO(), ssl.MemoryBIO()
    client = client_ctx.wrap_bio(to_client, to_server, server_hostname=hostname)
    from_client, from_server = ssl.MemoryBIO(), ssl.MemoryBIO()
    server = server_ctx.wrap_bio(from_client, from_server, server_side=True)
    done = {"client": False, "server": False}
    for _ in range(10):
        for side, obj in (("client", client), ("server", server)):
            if not done[side]:
                try:
                    obj.do_handshake()
                    done[side] = True
                except ssl.SSLWantReadError:
                    pass
        from_client.write(to_server.read())
        to_client.write(from_server.read())
        if all(done.values()):
            return
    raise AssertionError(f"handshake didn't finish: {done}")


@pytest.fixture
def current(tmp_path: Path) -> TlsFiles:
    """Made as `make dev` makes them, valid on this machine's clock (read in `tools/`, not here)."""
    assert dev_tls.main(["--dir", str(tmp_path)]) == 0
    return TlsFiles.in_dir(tmp_path.resolve())


@pytest.mark.parametrize("hostname", ["localhost", "127.0.0.1", "::1"])
def test_strict_client_accepts_each_name(current: TlsFiles, hostname: str) -> None:
    _handshake(current, hostname)


def test_strict_client_refuses_another_name(current: TlsFiles) -> None:
    with pytest.raises(ssl.SSLCertVerificationError, match=r"(?i)hostname|ip address"):
        _handshake(current, "example.com")


def test_ca_cannot_vouch_for_another_name(current: TlsFiles) -> None:
    """The name constraints: a leaf for another name, signed by the dev CA key itself, is still refused."""
    ca = dev_tls.load_pair(current.ca_cert, current.ca_key)
    assert ca is not None
    made_at = ca[0].not_valid_before_utc + dev_tls.BACKDATE  # when `current` was made: no clock read here
    cert, key = dev_tls.issue_leaf(ca, made_at, frozenset({x509.DNSName("example.com")}))
    dev_tls._write_cert(current.leaf_cert, cert)
    dev_tls._write_key(current.leaf_key, key)
    with pytest.raises(ssl.SSLCertVerificationError, match=r"(?i)permitted|name constraint|subtree"):
        _handshake(current, "example.com")


def test_ca_cannot_vouch_for_a_client(current: TlsFiles, tmp_path: Path) -> None:
    """Security review MAJOR 1: the CA's EKU is serverAuth only, so a client cert its own key signs, for a
    name its constraints allow, is still refused by a server that trusts the CA."""
    ca = dev_tls.load_pair(current.ca_cert, current.ca_key)
    assert ca is not None
    made_at = ca[0].not_valid_before_utc + dev_tls.BACKDATE
    key = ec.generate_private_key(ec.SECP256R1())
    cert = (
        dev_tls._builder(
            x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "localhost")]), ca[0].subject, key, made_at, 30
        )
        .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
        .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.CLIENT_AUTH]), critical=False)
        .add_extension(x509.SubjectAlternativeName([x509.DNSName("localhost")]), critical=False)
        .add_extension(x509.AuthorityKeyIdentifier.from_issuer_public_key(ca[1].public_key()), critical=False)
        .sign(ca[1], hashes.SHA256())
    )
    client = (tmp_path / "client.pem", tmp_path / "client_key.pem")
    dev_tls._write_cert(client[0], cert)
    dev_tls._write_key(client[1], key)
    with pytest.raises(ssl.SSLError, match=r"(?i)purpose"):
        _handshake(current, "localhost", client)
