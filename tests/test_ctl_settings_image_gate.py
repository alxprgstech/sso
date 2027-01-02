"""Unit-test refusal of Docker fixture drift; real image acceptance remains separate."""

from copy import deepcopy

import pytest

from scripts.check_ctl_settings_image import _assert_isolated


@pytest.fixture
def synthetic_inspection():
    image = "sha256:" + "a" * 64
    request = {
        "Image": image,
        "User": "10001:10001",
        "WorkingDir": "/app",
        "Entrypoint": ["/usr/local/bin/python", "-I", "-B", "-m", "app.validate_settings"],
        "Env": ["ENVIRONMENT=production", "PATH=/usr/local/bin:/usr/bin:/bin"],
    }
    inspection = {
        "Name": "/synthetic",
        "Image": image,
        "State": {"Status": "created"},
        "Config": {
            "User": request["User"],
            "WorkingDir": request["WorkingDir"],
            "Entrypoint": request["Entrypoint"][:1],
            "Cmd": request["Entrypoint"][1:],
            "Healthcheck": {"Test": ["NONE"]},
            "Tty": False,
            "OpenStdin": False,
            "AttachStdin": False,
            "Env": list(request["Env"]),
        },
        "HostConfig": {
            "NetworkMode": "none",
            "ReadonlyRootfs": True,
            "CapDrop": ["ALL"],
            "CapAdd": None,
            "Privileged": False,
            "SecurityOpt": ["no-new-privileges"],
            "PidsLimit": 64,
            "NanoCpus": 1_000_000_000,
            "Memory": 256 * 1024 * 1024,
            "MemorySwap": 256 * 1024 * 1024,
            "LogConfig": {"Type": "none"},
            "RestartPolicy": {"Name": "no"},
        },
        "Mounts": [],
        "NetworkSettings": {"Networks": {"none": {}}},
    }
    return inspection, request


def test_exact_image_fixture_inspection(synthetic_inspection):
    inspection, request = synthetic_inspection
    _assert_isolated(inspection, "synthetic", request)
    inspection["HostConfig"]["SecurityOpt"] = ["no-new-privileges:true"]
    _assert_isolated(inspection, "synthetic", request)


@pytest.mark.parametrize(
    ("group", "field", "replacement"),
    [
        ("HostConfig", "SecurityOpt", []),
        ("HostConfig", "SecurityOpt", ["no-new-privileges", "seccomp=unconfined"]),
        ("HostConfig", "Privileged", True),
        ("HostConfig", "Devices", [{"PathOnHost": "/dev/null"}]),
        ("HostConfig", "NetworkMode", "bridge"),
        ("HostConfig", "ReadonlyRootfs", False),
        ("HostConfig", "RestartPolicy", {"Name": "always"}),
        ("HostConfig", "MemorySwap", 0),
        ("Config", "Tty", True),
        ("Config", "OpenStdin", True),
        ("Config", "AttachStdin", True),
        ("Config", "Healthcheck", {"Test": ["CMD", "true"]}),
        ("Config", "Env", ["ENVIRONMENT=development"]),
    ],
)
def test_image_fixture_refuses_drift(synthetic_inspection, group, field, replacement):
    inspection, request = synthetic_inspection
    mutated = deepcopy(inspection)
    mutated[group][field] = replacement
    with pytest.raises(RuntimeError):
        _assert_isolated(mutated, "synthetic", request)
