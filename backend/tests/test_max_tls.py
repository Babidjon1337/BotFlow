"""MAX-specific certificate trust: real TLS verification with a synthetic CA."""

import asyncio
import ssl
from datetime import datetime, timedelta, timezone

import httpx
import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID

from services.max_api import MAX_API_BASE_URL, MaxAPI, MaxAPIError, MaxTLSConfigError, _max_verify


@pytest.fixture
def test_ca(tmp_path):
    """Two private CAs, one server leaf; no externally trusted/test certificates on disk."""
    now = datetime.now(timezone.utc)

    def issue(name, key, *, issuer=None, issuer_key=None):
        subject = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, name)])
        cert = (
            x509.CertificateBuilder()
            .subject_name(subject)
            .issuer_name(issuer.subject if issuer else subject)
            .public_key(key.public_key())
            .serial_number(x509.random_serial_number())
            .not_valid_before(now - timedelta(hours=1))
            .not_valid_after(now + timedelta(hours=1))
            .add_extension(x509.BasicConstraints(ca=issuer is None, path_length=None), critical=True)
        )
        if issuer:
            cert = cert.add_extension(
                x509.SubjectAlternativeName([x509.DNSName(name)]), critical=False,
            ).add_extension(
                x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]), critical=False,
            )
        return cert.sign(issuer_key or key, hashes.SHA256())

    ca_key, unrelated_key, leaf_key = (
        rsa.generate_private_key(public_exponent=65537, key_size=2048) for _ in range(3)
    )
    ca = issue("test-max-ca", ca_key)
    other_ca = issue("unrelated-test-ca", unrelated_key)
    host = "platform-api2.max.ru"
    leaf = issue(host, leaf_key, issuer=ca, issuer_key=ca_key)
    cafile, otherfile, certfile, keyfile = [
        tmp_path / name for name in ("ca.pem", "other.pem", "leaf.pem", "leaf-key.pem")
    ]
    for path, cert in ((cafile, ca), (otherfile, other_ca), (certfile, leaf)):
        path.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    keyfile.write_bytes(leaf_key.private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption(),
    ))
    server = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    server.load_cert_chain(certfile, keyfile)
    return cafile, otherfile, server


def handshake(client, server, hostname):
    """Exchange real TLS records without opening sockets."""
    ci, co, si, so = (ssl.MemoryBIO() for _ in range(4))
    peer = client.wrap_bio(ci, co, server_hostname=hostname)
    listener = server.wrap_bio(si, so, server_side=True)
    finished = set()
    for _ in range(30):
        for side, outgoing, incoming in ((peer, co, si), (listener, so, ci)):
            if side not in finished:
                try:
                    side.do_handshake()
                except ssl.SSLWantReadError:
                    pass
                else:
                    finished.add(side)
            incoming.write(outgoing.read())
        if len(finished) == 2:
            return
    pytest.fail("TLS handshake did not finish")


def test_extra_ca_adds_trust_without_disabling_name_or_chain_checks(monkeypatch, test_ca):
    cafile, otherfile, server = test_ca
    monkeypatch.delenv("SSL_CERT_FILE", raising=False)
    monkeypatch.delenv("SSL_CERT_DIR", raising=False)
    monkeypatch.delenv("MAX_CA_CERT_FILE", raising=False)
    assert _max_verify(f"{MAX_API_BASE_URL}/me") is True
    usual = httpx.create_ssl_context()
    base_roots = set(usual.get_ca_certs(binary_form=True))
    assert base_roots
    with pytest.raises(ssl.SSLCertVerificationError):
        handshake(usual, server, "platform-api2.max.ru")

    monkeypatch.setenv("MAX_CA_CERT_FILE", str(otherfile))
    with pytest.raises(ssl.SSLCertVerificationError):
        handshake(_max_verify(MAX_API_BASE_URL), server, "platform-api2.max.ru")

    monkeypatch.setenv("MAX_CA_CERT_FILE", str(cafile))
    extended = _max_verify(MAX_API_BASE_URL)
    assert extended.check_hostname and extended.verify_mode == ssl.CERT_REQUIRED
    assert base_roots < set(extended.get_ca_certs(binary_form=True))
    handshake(extended, server, "platform-api2.max.ru")
    with pytest.raises(ssl.SSLCertVerificationError, match="Hostname mismatch"):
        handshake(extended, server, "different.example")


@pytest.mark.parametrize("configured", ["missing", "malformed"])
def test_unreadable_or_bad_ca_fails_closed(monkeypatch, tmp_path, configured):
    cafile = tmp_path / "does-not-display-path.pem"
    if configured == "malformed":
        cafile.write_text("not a certificate")
    monkeypatch.setenv("MAX_CA_CERT_FILE", str(cafile))
    with pytest.raises(MaxTLSConfigError) as raised:
        _max_verify(f"{MAX_API_BASE_URL}/me")
    assert str(cafile) not in str(raised.value)
    assert _max_verify("https://iu.oneme.ru/upload") is True
    assert _max_verify("https://platform-api2.max.ru.other.example/me") is True
    assert _max_verify("https://platform-api2.max.ru@other.example/me") is True
    assert _max_verify("https://platform-api2.max.ru:4443/me") is True


def test_only_canonical_requests_receive_added_trust_and_never_redirect(monkeypatch, test_ca):
    cafile, _, _ = test_ca
    monkeypatch.setenv("MAX_CA_CERT_FILE", str(cafile))
    seen = []
    real_client = httpx.AsyncClient
    responses = {
        "/me": {"user_id": 25, "is_bot": True},
        "/subscriptions": {"success": True},
        "/messages": {"message": {"body": {"mid": "synthetic"}}},
        "/uploads": {"url": "https://iu.oneme.ru/upload"},
        "/upload": {"photos": {"photo": {"token": "synthetic-photo"}}},
    }

    def client_factory(**settings):
        verification = settings.pop("verify", True)

        def respond(req):
            assert req.headers["authorization"] == "synthetic-client-token"
            seen.append((req.url.host, req.url.path, verification))
            if req.url.path == "/answers":
                return httpx.Response(302, headers={"Location": "https://unrelated.example/move"})
            return httpx.Response(200, json=responses[req.url.path])

        # Set the client's default to follow redirects, so only an explicit
        # per-request opt-out keeps the credential-bearing request on its origin.
        return real_client(transport=httpx.MockTransport(respond), follow_redirects=True, **settings)

    monkeypatch.setattr(httpx, "AsyncClient", client_factory)

    async def exercise():
        api = MaxAPI("synthetic-client-token")
        await api.get_me()
        await api.set_webhook("https://hooks.example/test", "synthetic-hook", ["bot_started"])
        await api.send_message(43, "synthetic response")
        assert await api.upload_image(b"fake fixture", "test.png", "image/png") == "synthetic-photo"
        with pytest.raises(MaxAPIError) as raised:
            await api.answer_callback("synthetic-callback")
        assert raised.value.status_code == 302

    asyncio.run(exercise())
    assert [path for _, path, _ in seen] == ["/me", "/subscriptions", "/messages", "/uploads", "/upload", "/answers"]
    for host, _, verify in seen:
        if host == "iu.oneme.ru":
            assert verify is True
        else:
            assert host == "platform-api2.max.ru"
            assert isinstance(verify, ssl.SSLContext) and verify.verify_mode == ssl.CERT_REQUIRED
