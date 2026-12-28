"""Generate synthetic loopback TLS and real application cookie headers for Chromium QA."""

import datetime
import json
import pathlib
import sys

from app.config import Settings
from app.core.cookies import (
    AuthCookiePolicy,
    clear_auth_cookie,
    set_auth_cookie,
    set_oidc_interaction_cookie,
)
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509 import IPAddress
from cryptography.x509.oid import NameOID
from fastapi import Request, Response

out_dir = pathlib.Path(sys.argv[1])
key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
subject = issuer = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "127.0.0.1")])
now = datetime.datetime.now(datetime.timezone.utc)
cert = (
    x509.CertificateBuilder()
    .subject_name(subject)
    .issuer_name(issuer)
    .public_key(key.public_key())
    .serial_number(x509.random_serial_number())
    .not_valid_before(now - datetime.timedelta(minutes=5))
    .not_valid_after(now + datetime.timedelta(hours=1))
    .add_extension(
        x509.SubjectAlternativeName([IPAddress(__import__("ipaddress").ip_address("127.0.0.1"))]),
        critical=False,
    )
    .sign(key, hashes.SHA256())
)
(out_dir / "cert.pem").write_bytes(cert.public_bytes(serialization.Encoding.PEM))
(out_dir / "key.pem").write_bytes(
    key.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.TraditionalOpenSSL,
        serialization.NoEncryption(),
    )
)


def request(scheme: str) -> Request:
    return Request(
        {"type": "http", "scheme": scheme, "path": "/", "headers": [(b"host", b"127.0.0.1")]}
    )


dev = Settings(_env_file=None)
secure_settings = Settings(_env_file=None)
secure_request = request("https")
dev_request = request("http")


def set_header(policy, value, *, interaction=False, max_age=3600):
    response = Response()
    setter = set_oidc_interaction_cookie if interaction else set_auth_cookie
    setter(response, policy, value, max_age=max_age)
    return response.headers["set-cookie"]


def clear_header(req, settings, name=None):
    response = Response()
    clear_auth_cookie(response, req, settings, name)
    return response.headers["set-cookie"]


manifest = {
    "cert": str(out_dir / "cert.pem"),
    "key": str(out_dir / "key.pem"),
    "secureSetSession": set_header(
        AuthCookiePolicy(secure_request, secure_settings), "secure-session"
    ),
    "secureClearSession": clear_header(secure_request, secure_settings),
    "secureSetInteraction": set_header(
        AuthCookiePolicy(secure_request, secure_settings),
        "secure-interaction",
        interaction=True,
        max_age=300,
    ),
    "secureClearInteraction": clear_header(
        secure_request, secure_settings, name="__Host-oidc_interaction"
    ),
    "devSetSession": set_header(AuthCookiePolicy(dev_request, dev), "dev-session"),
    "devClearSession": clear_header(dev_request, dev),
}
print(json.dumps(manifest))
