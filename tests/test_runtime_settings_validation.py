"""Isolated subprocess tests for SSO runtime Settings; no external service."""

import hashlib
import importlib.util
import json
import os
import secrets
import string
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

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
        cls.previous_pem = (
            rsa.generate_private_key(public_exponent=65537, key_size=2048)
            .public_key()
            .public_bytes(
                serialization.Encoding.PEM,
                serialization.PublicFormat.SubjectPublicKeyInfo,
            )
            .decode("ascii")
        )

    def consumer_request(self, env):
        # Use the exact vendored CTL module, not a reimplementation
        # of the consumer's request construction or receipt validation.
        repo = Path(__file__).resolve().parents[1]
        spec = importlib.util.spec_from_file_location(
            "sso_ctl_settings_consumer", repo / "deploy/ec2/ssoctl.py"
        )
        ctl = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(ctl)
        from ctl import settings_probe

        marker = "deploy/runtime-settings-validation.json"
        raw = (repo / marker).read_bytes()
        blob = hashlib.sha1(b"blob %d\0" % len(raw) + raw, usedforsecurity=False).hexdigest()
        contract = settings_probe.source_contract(
            SimpleNamespace(app="sso"),
            "a" * 40,
            tree={marker: {"sha": blob, "mode": "100644", "size": len(raw)}},
            context=repo,
        )
        self.assertEqual(contract, {"status": "advertised", "blob": blob})
        fixture_path = "/usr/local/bin:/usr/bin:/bin"
        env["PATH"] = fixture_path
        cmd = [
            "uvicorn",
            "app.main:app",
            "--host",
            "0.0.0.0",
            "--port",
            "8000",
            "--no-proxy-headers",
        ]
        dockerfile = (repo / "backend/Dockerfile").read_text(encoding="utf-8")
        self.assertIn("WORKDIR /app\n", dockerfile)
        self.assertIn("USER 10001:10001\n", dockerfile)
        self.assertIn(
            'LABEL tech.alxprgs.runtime-settings-validation="alxprgs.runtime-settings-validation/v1"',
            dockerfile,
        )
        self.assertEqual(json.loads(dockerfile.splitlines()[-1].removeprefix("CMD ")), cmd)
        request, mount_digests = settings_probe._runtime_request(
            "sso",
            "sha256:" + "1" * 64,
            {"Env": ["PATH=" + fixture_path], "User": "10001:10001", "Cmd": cmd},
            "app",
            {"environment": env},
        )
        self.assertEqual(mount_digests, {})
        self.assertEqual(request["WorkingDir"], "/app")
        self.assertEqual(request["User"], "10001:10001")
        self.assertTrue(request["NetworkDisabled"])
        self.assertEqual(request["HostConfig"]["NetworkMode"], "none")
        self.assertTrue(request["HostConfig"]["ReadonlyRootfs"])
        self.assertEqual(request["HostConfig"]["CapDrop"], ["ALL"])
        self.assertEqual(request["HostConfig"]["Mounts"], [])
        self.assertEqual(
            request["Entrypoint"],
            ["/usr/local/bin/python", "-I", "-B", "-m", "app.validate_settings"],
        )
        # Docker itself is covered separately. Substitute only the
        # isolated native interpreter and fixture cwd in this test.
        command = [sys.executable, *request["Entrypoint"][1:]]
        env = dict(entry.split("=", 1) for entry in request["Env"])
        return ctl, settings_probe, command, env

    def verify_consumer_result(self, ctl, settings_probe, result):
        receipt = {
            "returncode": result.returncode,
            "stdout": result.stdout,
            "stderr": result.stderr,
        }
        if result.returncode == 0:
            settings_probe.verify_probe_receipt("sso", **receipt)
            with self.assertRaises(ctl.OperationError):
                settings_probe.verify_probe_receipt(
                    "sso", **(receipt | {"stdout": result.stdout + b"\n"})
                )
        else:
            with self.assertRaises(ctl.OperationError):
                settings_probe.verify_probe_receipt("sso", **receipt)

    def invoke(
        self,
        *,
        file_key=False,
        previous_file_key=False,
        ambient=None,
        args=(),
        audit=False,
        consumer=False,
        **overrides,
    ):
        origin = "https://auth.example.invalid"
        env = {
            "PATH": os.defpath,
            "ENVIRONMENT": "production",
            "SESSION_SECRET_KEY": secrets.token_hex(64) + string.ascii_uppercase,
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
            root = Path(work)
            if file_key:
                key_file = root / "key.pem"
                key_file.write_text(self.pem, encoding="ascii")
                env["JWT_PRIVATE_KEY_PEM"] = str(key_file)
            if previous_file_key:
                key_file = root / "previous.pem"
                key_file.write_text(self.previous_pem, encoding="ascii")
                env["JWT_PREVIOUS_PUBLIC_KEY_PEM"] = str(key_file)
                env["JWT_PREVIOUS_KEY_ID"] = "previous-synthetic-acceptance-v1"
                env["JWT_PREVIOUS_KEY_VALID_UNTIL"] = "2099-01-01T00:00:00Z"
            if ambient == "file":
                (root / ".env").write_text("ENVIRONMENT=production\n", encoding="ascii")
            elif ambient == "directory":
                (root / ".env").mkdir()
            elif ambient == "dangling":
                (root / ".env").symlink_to(root / "absent")
            command = [sys.executable, "-I", "-B", "-m", "app.validate_settings", *args]
            if consumer:
                ctl, settings_probe, command, env = self.consumer_request(env)
            if audit:
                # The ordinary tests above invoke the actual CLI. This extra
                # test also detects imports of runtime services and attempts
                # to open sockets or write files (except diagnostic /dev/null).
                command = [
                    sys.executable,
                    "-I",
                    "-B",
                    "-c",
                    """
import os, sys

violations = []

def guard(event, args):
    forbidden = (
        event.startswith("socket.") or event.startswith("subprocess.")
        or event in (
            "os.system", "os.exec", "os.fork", "os.posix_spawn", "os.mkdir",
            "os.remove", "os.rmdir", "os.rename", "os.chmod", "os.chown",
            "os.link", "os.symlink", "os.truncate", "os.utime", "os.putenv",
            "os.unsetenv", "os.chdir",
        )
    )
    if event == "import" and str(args[0]).startswith(
        ("app.main", "app.database", "app.services", "sqlalchemy", "psycopg", "asyncpg")
    ):
        forbidden = True
    if event == "open" and len(args) == 3:
        path, _, flags = args
        forbidden = forbidden or (
            isinstance(flags, int)
            and flags & (os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_TRUNC | os.O_APPEND)
            and path != os.devnull
        )
    if forbidden:
        violations.append(event)
        raise AssertionError("Unexpected Settings side effect")

sys.addaudithook(guard)
from app.validate_settings import main

rc = main()
assert not violations
assert {name for name in sys.modules if name.startswith("app.")} == {
    "app.config", "app.core", "app.core.key_material", "app.validate_settings"
}
raise SystemExit(rc)
""",
                ]
            result = subprocess.run(
                command,
                cwd=work,
                env=env,
                capture_output=True,
                timeout=15,
            )
        if consumer:
            self.verify_consumer_result(ctl, settings_probe, result)
        self.assertEqual(result.stderr, b"")
        expected = "valid" if result.returncode == 0 else "invalid"
        self.assertIn(result.returncode, (0, 1))
        self.assertEqual(
            result.stdout,
            json.dumps(
                {
                    "schema": "alxprgs.runtime-settings-validation/v1",
                    "application": "sso",
                    "status": expected,
                },
                separators=(",", ":"),
                sort_keys=True,
            ).encode("ascii")
            + b"\n",
        )
        return result.returncode

    def test_pinned_ctl_accepts_real_settings_receipt(self):
        self.assertEqual(self.invoke(consumer=True), 0)

    def test_pinned_ctl_refuses_real_invalid_settings_receipt(self):
        self.assertEqual(self.invoke(consumer=True, ENVIRONMENT="development"), 1)

    def test_multiline_production_pem(self):
        self.assertEqual(self.invoke(), 0)

    def test_file_key(self):
        self.assertEqual(self.invoke(file_key=True), 0)

    def test_private_and_previous_file_keys(self):
        self.assertEqual(self.invoke(file_key=True, previous_file_key=True), 0)

    def test_previous_key_without_retirement_refused(self):
        self.assertEqual(
            self.invoke(
                JWT_PREVIOUS_PUBLIC_KEY_PEM=self.previous_pem,
                JWT_PREVIOUS_KEY_ID="previous-synthetic-acceptance-v1",
            ),
            1,
        )

    def test_invalid_key_no_secret_output(self):
        with tempfile.TemporaryDirectory() as directory:
            missing = Path(directory) / "missing.pem"
            self.assertEqual(self.invoke(JWT_PRIVATE_KEY_PEM=str(missing)), 1)

    def test_development_profile_refused(self):
        self.assertEqual(self.invoke(ENVIRONMENT="development"), 1)

    def test_mismatched_origin_refused(self):
        self.assertEqual(self.invoke(BASE_URL="https://other.example.invalid"), 1)

    def test_invalid_mfa_configuration_refused(self):
        self.assertEqual(
            self.invoke(FEATURE_TOTP_ENABLED="false", FEATURE_PASSKEY_ENABLED="false"), 1
        )

    def test_incomplete_resend_refused(self):
        self.assertEqual(self.invoke(EMAIL_PROVIDER="resend", RESEND_API_KEY=""), 1)

    def test_ambient_dotenv_refused(self):
        self.assertEqual(self.invoke(ambient="file"), 1)
        self.assertEqual(self.invoke(ambient="directory"), 1)

    @unittest.skipUnless(os.name == "posix", "POSIX symlink fixture")
    def test_dangling_dotenv_symlink_refused(self):
        self.assertEqual(self.invoke(ambient="dangling"), 1)

    @unittest.skipUnless(os.name == "posix", "POSIX case-sensitive environment fixture")
    def test_casefold_environment_duplicates_refused(self):
        self.assertEqual(self.invoke(environment="production"), 1)
        self.assertEqual(self.invoke(environment="development"), 1)

    def test_arguments_refused_without_echo(self):
        self.assertEqual(self.invoke(args=("secret-canary-argument",)), 1)

    def test_settings_only_no_runtime_import_or_write(self):
        self.assertEqual(self.invoke(audit=True), 0)


if __name__ == "__main__":
    unittest.main()
