"""The Node versions aws/amplify builds an app with, as `[project] runtime` values, with each version's end of life, and the rewrite of amplify.yml's `nvm use` when the setting changes."""

from __future__ import annotations

import re
from datetime import date
from pathlib import Path

from action_platform.core.language_runtime import RuntimeVersion

NODE = [
    RuntimeVersion("nodejs22.x", "node", "Node.js 22", date(2027, 4, 30)),
    RuntimeVersion("nodejs24.x", "node", "Node.js 24", date(2028, 4, 30)),
    RuntimeVersion("nodejs26.x", "node", "Node.js 26", date(2029, 4, 30)),
]
NVM_USE = re.compile(r"^(\s*-\s*nvm use)(?:[ \t]+\S+)?[ \t]*$", re.MULTILINE)
MAJOR = re.compile(r"nodejs(\d+)\.x")


def runtimes_of(language: str) -> list[RuntimeVersion]:
    """The Node versions for a Node app; none for another language, which aws/amplify does not build."""
    return list(NODE) if language == "node" else []


def pin(root: Path, runtime: str, buildspec: str = "amplify.yml") -> list[str]:
    """amplify.yml's `nvm use` set to the major version of `runtime`; the paths changed, none when it already uses it, there is no buildspec or `runtime` is no Node version."""
    found = MAJOR.fullmatch(runtime)
    file = root / buildspec

    if found is None or not file.is_file():
        return []

    text = file.read_text(encoding="utf-8")
    changed = NVM_USE.sub(rf"\g<1> {found.group(1)}", text, count=1)

    if changed == text:
        return []

    file.write_text(changed, encoding="utf-8")

    return [buildspec]
