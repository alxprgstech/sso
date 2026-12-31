"""Isolated subprocess tests for SSO runtime Settings; no external service."""
import json
import os
import secrets
import subprocess
import sys
import tempfile
import unittest

from cryptography.fernet import Fernet
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa


class RuntimeSettingsValidationTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        cls.pem = key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        ).decode("ascii")

    def invoke(self, *, file_key=False, **overrides):
        origin = "https://auth.example.invalid"
        env = {
            "PATH": os.defpath,
            "ENVIRONMENT": "production",
            "SESSION_SECRET_KEY": secrets.token_hex(64),
            "TOTP_ENCRYPTION_KEY": Fernet.generate_key().decode("ascii"),
            "JWT_PRIVATE_KEY_PEM": self.pem,
            "JWT_KEY_ID": "synthetic-acceptance-v1",
            "OIDC_ISSUER": origin,
            "BASE_URL": origin,
            "FRONTEND_URL": origin,
            "WEBAUTHN_ORIGIN": origin,
            "WEBAUTHN_RP_ID": "auth.example.invalid",
            "SMTP_USE_TLS": "true",
        }
        env.update(overrides)
        with tempfile.TemporaryDirectory() as work:
            if file_key:
                from pathlib import Path

                key_file = Path(work) / "key.pem"
                key_file.write_text(self.pem, encoding="ascii")
                env["JWT_PRIVATE_KEY_PEM"] = str(key_file)
            result = subprocess.run(
                [sys.executable, "-I", "-B", "-m", "app.validate_settings"],
                cwd=work, env=env, capture_output=True, text=True, timeout=15,
            )
        self.assertEqual(result.stderr, "")
        expected = "valid" if result.returncode == 0 else "invalid"
        self.assertIn(result.returncode, (0, 1))
        self.assertEqual(json.loads(result.stdout), {
            "schema": "alxprgs.runtime-settings-validation/v1",
            "application": "sso",
            "status": expected,
        })
        return result.returncode

    def test_multiline_production_pem(self):
        self.assertEqual(self.invoke(), 0)

    def test_file_key(self):
        self.assertEqual(self.invoke(file_key=True), 0)

    def test_invalid_key_no_secret_output(self):
        self.assertEqual(self.invoke(JWT_PRIVATE_KEY_PEM="secret-canary-missing.pem"), 1)

    def test_development_profile_refused(self):
        self.assertEqual(self.invoke(ENVIRONMENT="development"), 1)

    def test_mismatched_origin_refused(self):
        self.assertEqual(self.invoke(BASE_URL="https://other.example.invalid"), 1)

    def test_invalid_mfa_configuration_refused(self):
        self.assertEqual(self.invoke(FEATURE_TOTP_ENABLED="false", FEATURE_PASSKEY_ENABLED="false"), 1)

    def test_incomplete_resend_refused(self):
        self.assertEqual(self.invoke(EMAIL_PROVIDER="resend", RESEND_API_KEY=""), 1)


if __name__ == "__main__":
    unittest.main()
