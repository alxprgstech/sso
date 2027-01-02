"""Check a locally built SSO image's actual isolated CTL Settings receipt.

No network, real credentials, production services, image pulls, build or
persistent volumes. This is a synthetic image/producer check, not production
Compose admission or a verified forward migration.
"""

from __future__ import annotations

import base64
import importlib.util
import json
import os
import re
import secrets
import shutil
import string
import subprocess
import tempfile
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
_IMAGE = re.compile(r"sha256:[0-9a-f]{64}")
_CONTAINER = re.compile(r"[0-9a-f]{64}")


def _command(args, *, env=None, timeout=30, data=None):
    # Do not inherit daemon selection, plugin settings, loader overrides or
    # credentials. The Docker CLI and socket are fixed by the caller.
    clean = {"PATH": os.defpath, "LANG": "C.UTF-8"} if env is None else env
    return subprocess.run(
        args, capture_output=True, env=clean, timeout=timeout, check=False, input=data
    )


def _require(condition, message):
    if not condition:
        raise RuntimeError(message)


def _output(result):
    if result.returncode or result.stderr:
        raise RuntimeError("Local Docker Settings fixture command refused")
    return result.stdout


def _operator():
    spec = importlib.util.spec_from_file_location(
        "sso_ctl_image_smoke", ROOT / "deploy/ec2/ssoctl.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _synthetic_environment():
    openssl = shutil.which("openssl")
    if openssl is None:
        raise RuntimeError("OpenSSL is required for the synthetic Settings key")
    pem = _command(
        [openssl, "genpkey", "-algorithm", "RSA", "-pkeyopt", "rsa_keygen_bits:2048"],
    )
    # OpenSSL key-generation progress is diagnostic; never output the bytes.
    if pem.returncode or not pem.stdout:
        raise RuntimeError("Synthetic Settings key generation refused")
    verified = _command([openssl, "pkey", "-check", "-noout"], data=pem.stdout)
    if verified.returncode:
        raise RuntimeError("Synthetic Settings key validation refused")
    origin = "https://auth.example.invalid"
    return {
        "ENVIRONMENT": "production",
        "SESSION_SECRET_KEY": secrets.token_hex(64) + string.ascii_uppercase,
        "TOTP_ENCRYPTION_KEY": base64.urlsafe_b64encode(secrets.token_bytes(32)).decode("ascii"),
        "JWT_PRIVATE_KEY_PEM": pem.stdout.decode("ascii"),
        "JWT_KEY_ID": "synthetic-image-acceptance",
        "OIDC_ISSUER": origin,
        "BASE_URL": origin,
        "FRONTEND_URL": origin,
        "WEBAUTHN_ORIGIN": origin,
        "WEBAUTHN_RP_ID": "auth.example.invalid",
        "SMTP_USE_TLS": "true",
    }


def _inspect(docker, kind, identity):
    result = json.loads(_output(_command([*docker, kind, "inspect", identity])))
    if len(result) != 1 or not isinstance(result[0], dict):
        raise RuntimeError("Local Docker fixture inspection ambiguous")
    return result[0]


def _create(docker, name, request):
    if request["HostConfig"]["Mounts"]:
        raise RuntimeError("Unexpected mount in isolated image fixture")
    env = dict(value.split("=", 1) for value in request["Env"])
    # Only image defaults and fresh synthetic fixture keys are inherited. The
    # executable, socket and CLI config are fixed outside this environment.
    create = [
        *docker,
        "create",
        "--name",
        name,
        "--restart=no",
        "--pull=never",
        "--network=none",
        "--read-only",
        "--cap-drop=ALL",
        "--security-opt=no-new-privileges",
        "--pids-limit=64",
        "--cpus=1",
        "--memory=256m",
        "--memory-swap=256m",
        "--log-driver=none",
        "--no-healthcheck",
        "--user",
        request["User"],
        "--workdir",
        request["WorkingDir"],
        "--entrypoint",
        request["Entrypoint"][0],
    ]
    for key in sorted(env):
        create += ["--env", key]
    create += [request["Image"], *request["Entrypoint"][1:]]
    result = _command(create, env=env)
    container = result.stdout.decode("ascii", errors="replace").strip()
    if not _CONTAINER.fullmatch(container):
        raise RuntimeError("Synthetic Settings container create refused; no proven cleanup ID")
    return container, bool(result.returncode or result.stderr)


def _assert_isolated(container, name, request):
    config, host = container["Config"], container["HostConfig"]
    _require(
        container["Name"] == "/" + name and container["Image"] == request["Image"],
        "Unexpected synthetic Settings container identity",
    )
    _require(container["State"]["Status"] == "created", "Settings fixture was not created")
    _require(
        config["User"] == request["User"] and config["WorkingDir"] == request["WorkingDir"],
        "Settings fixture UID or workdir differs",
    )
    _require(
        config["Entrypoint"] + config["Cmd"] == request["Entrypoint"],
        "Settings fixture argv differs",
    )
    _require(
        config["Healthcheck"]["Test"] == ["NONE"]
        and not config["Tty"]
        and not config["OpenStdin"]
        and not config["AttachStdin"],
        "Settings fixture health/stdio differs",
    )
    actual_env = dict(entry.split("=", 1) for entry in config["Env"])
    _require(
        len(actual_env) == len(config["Env"])
        and actual_env == dict(entry.split("=", 1) for entry in request["Env"]),
        "Settings fixture environment differs",
    )
    _require(
        host["NetworkMode"] == "none" and host["ReadonlyRootfs"],
        "Settings fixture network or filesystem isolation differs",
    )
    _require(
        host["CapDrop"] == ["ALL"]
        and not host["CapAdd"]
        and not host["Privileged"]
        and host["SecurityOpt"] in (["no-new-privileges"], ["no-new-privileges:true"]),
        "Settings fixture capability/privilege isolation differs",
    )
    _require(
        host["PidsLimit"] == 64
        and host["NanoCpus"] == 1_000_000_000
        and host["Memory"] == host["MemorySwap"] == 256 * 1024 * 1024,
        "Settings fixture resource limits differ",
    )
    _require(
        host["LogConfig"]["Type"] == "none" and host["RestartPolicy"]["Name"] == "no",
        "Settings fixture logging/restart differs",
    )
    _require(
        not any(
            host.get(key)
            for key in (
                "PortBindings",
                "Binds",
                "VolumesFrom",
                "Devices",
                "DeviceRequests",
                "GroupAdd",
                "PublishAllPorts",
                "Tmpfs",
                "Links",
                "ExtraHosts",
            )
        )
        and not container["Mounts"],
        "Settings fixture mount/device/port inventory differs",
    )
    _require(
        not container["NetworkSettings"]["Networks"].keys() - {"none"},
        "Settings fixture network attachment differs",
    )


def _probe(docker, operator, settings, image, config, environment, valid):
    request, mounts = settings._runtime_request(
        "sso", image, config, "app", {"environment": environment}
    )
    _require(not mounts, "Unexpected fixture mount")
    name = "sso-settings-image-" + secrets.token_hex(16)
    container, warning = _create(docker, name, request)
    owned = False
    try:
        actual = _inspect(docker, "container", container)
        _require(
            actual.get("Id") == container
            and actual.get("Name") == "/" + name
            and actual.get("Image") == image,
            "Unproven fixture cleanup identity",
        )
        owned = True
        _require(not warning, "Docker reported unexpected fixture creation diagnostics")
        _assert_isolated(actual, name, request)
        result = _command([*docker, "start", "--attach", container], timeout=60)
        state = _inspect(docker, "container", container)["State"]
        _require(
            state["Status"] == "exited"
            and state["ExitCode"] == result.returncode
            and state["OOMKilled"] is False
            and state["Running"] is False,
            "Settings fixture did not exit normally",
        )
        receipt = dict(returncode=result.returncode, stdout=result.stdout, stderr=result.stderr)
        if valid:
            settings.verify_probe_receipt("sso", **receipt)
        else:
            _require(
                result.returncode == 1
                and not result.stderr
                and result.stdout
                == b'{"application":"sso","schema":"alxprgs.runtime-settings-validation/v1","status":"invalid"}\n',
                "Expected exact invalid Settings receipt",
            )
            try:
                settings.verify_probe_receipt("sso", **receipt)
            except operator.OperationError:
                pass
            else:
                raise RuntimeError("CTL accepted an invalid Settings receipt")
    finally:
        if owned:
            _output(_command([*docker, "rm", "-f", container]))


def require_settings_producer(image_tag):
    """Use an isolated local Linux daemon, not an inherited Docker context."""
    docker_program = shutil.which("docker")
    if docker_program is None or not Path("/var/run/docker.sock").exists():
        raise RuntimeError("Local Linux Docker daemon required for Settings image acceptance")
    with tempfile.TemporaryDirectory(prefix="sso-settings-docker-") as config_dir:
        docker = [docker_program, "--host", "unix:///var/run/docker.sock", "--config", config_dir]
        operator = _operator()
        from ctl import settings_probe

        inspected = _inspect(docker, "image", image_tag)
        image = inspected.get("Id")
        if not isinstance(image, str) or not _IMAGE.fullmatch(image):
            raise RuntimeError("Invalid local candidate image ID")

        # The immutable ID is used for inspection and execution. The actual
        # CTL image contract checker receives Docker's real local inspect.
        def inspect_image(path):
            _require(path == "/images/" + image + "/json", "Unexpected image inspect path")
            return _inspect(docker, "image", image)

        config = settings_probe._image_config(
            SimpleNamespace(inspect=inspect_image),
            "sso",
            image,
        )
        environment = _synthetic_environment()
        _probe(docker, operator, settings_probe, image, config, environment, valid=True)
        _probe(
            docker,
            operator,
            settings_probe,
            image,
            config,
            environment | {"ENVIRONMENT": "development"},
            valid=False,
        )
    print("CTL Settings image acceptance: real isolated positive/negative receipts passed")


if __name__ == "__main__":
    require_settings_producer(os.getenv("SSO_BACKEND_TEST_IMAGE", "sso-backend-check"))
