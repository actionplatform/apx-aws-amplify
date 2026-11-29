"""The overlay's `amplify.yml`, run on the platform instead of in Amplify's own build: its preBuild and build commands in one shell, then its artifacts zipped for a manual deployment."""

from __future__ import annotations

import fnmatch
import io
import json
import os
import shutil
import zipfile
from dataclasses import dataclass
from pathlib import Path

import yaml
from action_platform.core.exception import DeployError
from action_platform.core.process import stream
from action_platform.runtime.logging import emit

SKIPPED = ("nvm ",)
SERVERS = ("express", "fastify", "koa", "@hapi/hapi", "@nestjs/core", "hono")


@dataclass(frozen=True)
class Buildspec:
    commands: list[str]
    base: str
    files: list[str]

    @classmethod
    def parse(cls, text: str) -> Buildspec:
        try:
            data = yaml.safe_load(text) or {}
        except yaml.YAMLError as e:
            raise DeployError(f"amplify.yml is not valid YAML: {e}") from e

        if not isinstance(data, dict):
            raise DeployError("amplify.yml is not a mapping")

        frontend = data.get("frontend") or {}

        if not frontend and data.get("applications"):
            raise DeployError(
                "amplify.yml declares applications (a monorepo); aws/amplify builds a single frontend"
            )

        phases = frontend.get("phases") or {}
        commands = [
            str(c)
            for phase in ("preBuild", "build")
            for c in ((phases.get(phase) or {}).get("commands") or [])
        ]
        artifacts = frontend.get("artifacts") or {}
        base = str(artifacts.get("baseDirectory") or "").strip().strip("/")

        if not base:
            raise DeployError("amplify.yml has no frontend.artifacts.baseDirectory")

        return cls(
            commands=commands,
            base=base,
            files=[str(f) for f in artifacts.get("files") or ["**/*"]],
        )

    @property
    def runnable(self) -> list[str]:
        """The commands the platform runs: `nvm use` is Amplify's image choosing Node, which the worker already has."""
        return [c for c in self.commands if not c.strip().startswith(SKIPPED)]

    @property
    def tools(self) -> list[str]:
        return sorted({c.split()[0] for c in self.runnable if c.split()})


def server_of(package_json: str | None) -> str | None:
    """The HTTP server framework a Node app depends on, which a static host cannot run."""
    if not package_json:
        return None

    try:
        deps = json.loads(package_json).get("dependencies") or {}
    except (ValueError, AttributeError):
        return None

    return next((name for name in SERVERS if name in deps), None)


def build_env() -> dict[str, str]:
    """The build's environment: the process's without AWS credentials or the platform's connection options, which the repository's commands never need."""
    return {
        k: v for k, v in os.environ.items() if not k.startswith(("AWS_", "AP_"))
    } | {"CI": "true"}


def build(root: Path, spec: Buildspec) -> Path:
    """Run the buildspec's commands in `root`; the directory its artifacts are in."""
    for skipped in sorted(set(spec.commands) - set(spec.runnable)):
        emit(f"aws/amplify: skipped `{skipped}`, the platform's Node is used")

    if spec.runnable:
        script = "set -e\n" + "\n".join(spec.runnable)
        result = stream(
            [shutil.which("bash") or "bash", "-c", script],
            cwd=root,
            env=build_env(),
        )

        if not result.ok:
            raise DeployError(
                f"the amplify.yml build failed: {result.output.strip()[-1500:]}"
            )

    out = root / spec.base

    if not out.is_dir():
        raise DeployError(
            f"amplify.yml's artifacts.baseDirectory {spec.base}/ is not there after the build: "
            "the build writes elsewhere, or the app is not a static site"
        )

    return out


def archive(out: Path, patterns: list[str]) -> bytes:
    """The artifacts under `out` that match `patterns`, zipped with `out` as the root."""
    buffer = io.BytesIO()
    count = 0

    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as zf:
        for path in sorted(out.rglob("*")):
            if not path.is_file():
                continue

            name = path.relative_to(out).as_posix()

            if any(matches(name, p) for p in patterns):
                zf.write(path, name)
                count += 1

    if not count:
        raise DeployError(f"no file under {out.name}/ matches {patterns}")

    return buffer.getvalue()


def matches(name: str, pattern: str) -> bool:
    if pattern in ("**/*", "**"):
        return True

    if pattern.startswith("**/"):
        return fnmatch.fnmatch(name, pattern) or fnmatch.fnmatch(name, pattern[3:])

    return fnmatch.fnmatch(name, pattern)
