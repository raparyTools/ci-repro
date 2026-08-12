"""Turn a job's `services:` block into a docker-compose.yml.

GitHub runs service containers as sidecars on a shared Docker network with
the job container, reachable by service name as hostname. docker compose
gives us the same shape locally without hand-rolling `docker network` calls.
"""
from __future__ import annotations

from typing import Any


def generate_compose(image_tag: str, services: dict[str, Any]) -> str:
    compose: dict[str, Any] = {
        "services": {
            "runner": {
                "build": ".",
                "image": image_tag,
                "working_dir": "/workspace",
                "volumes": ["../:/workspace"],
                "depends_on": list(services.keys()),
                "tty": True,
                "stdin_open": True,
            }
        }
    }
    for name, spec in services.items():
        svc: dict[str, Any] = {"image": spec.get("image", name)}
        if spec.get("env"):
            svc["environment"] = spec["env"]
        ports = spec.get("ports")
        if ports:
            svc["ports"] = [str(p) for p in ports]
        compose["services"][name] = svc

    return _to_yaml(compose)


def _to_yaml(data: dict) -> str:
    import yaml

    return yaml.safe_dump(data, sort_keys=False)
