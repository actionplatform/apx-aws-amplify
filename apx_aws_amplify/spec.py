"""What one call is about, resolved once from the target's options and the context: the scope, the Amplify app and branch names, the region and, for a connected account, the app's prefix and deploy role. Nothing here talks to AWS."""

from __future__ import annotations

import os
import re
from dataclasses import dataclass
from pathlib import Path

from action_platform.core.context import Context
from action_platform.core.exception import DeployError
from action_platform.core.naming import aws_prefix
from apx_aws_lambda.spec import PREFIX_TAG, Connected, Disk, Files

ROLE_ENV = ("AP_AWS_AMPLIFY_ROLE_ARN", "AP_AWS_LAMBDA_ROLE_ARN")
DEFAULT_REGION = "us-east-1"
BRANCH = re.compile(r"[^A-Za-z0-9_.\-/]")


@dataclass(frozen=True)
class Options:
    """What `[deploy]` in platform.toml passes to the target."""

    region: str = DEFAULT_REGION
    role_arn: str | None = None
    session_name: str = "action-platform"
    app: str | None = None
    name: str | None = None
    buildspec: str = "amplify.yml"
    health: str = "/"


@dataclass(frozen=True)
class Spec:
    context: Context
    files: Files
    scope: str
    version: str
    options: Options
    connected: Connected | None

    @classmethod
    def of(cls, ctx: Context, options: Options) -> Spec:
        return cls(
            context=ctx,
            files=getattr(ctx, "files", None) or Disk(ctx.repo_root),
            scope=ctx.stage or "dev",
            version=ctx.next_version,
            options=options,
            connected=_connected(ctx, options),
        )

    @property
    def root(self) -> Path:
        return self.context.repo_root

    @property
    def region(self) -> str:
        return self.options.region

    @property
    def app_name(self) -> str:
        """The Amplify app: the app's prefix in a connected account, else `name` or the repository's directory."""
        if self.connected:
            return self.connected.prefix

        if self.options.name:
            return self.options.name

        raise DeployError(
            "aws/amplify needs the Amplify app's name: set name under [deploy], or deploy from the platform with the AWS account connected"
        )

    @property
    def branch(self) -> str:
        """One Amplify branch per scope, named after it."""
        return BRANCH.sub("-", self.scope)

    @property
    def stage(self) -> str:
        return "PRODUCTION" if self.scope == "prod" else "DEVELOPMENT"

    @property
    def tags(self) -> dict[str, str]:
        return {PREFIX_TAG: self.connected.prefix} if self.connected else {}


def _connected(ctx: Context, options: Options) -> Connected | None:
    """The organization's connected account (the account ID or deploy role from the AWS Amplify or AWS Lambda connection) and the app's prefix from `AP_APP`, unless `[deploy]` names a role of its own."""
    if options.role_arn:
        return None

    role = next(
        (
            value.strip()
            for name in ROLE_ENV
            if (value := ctx.env.get(name) or os.environ.get(name))
        ),
        "",
    )

    if not role:
        return None

    if re.fullmatch(r"\d{12}", role):
        role = f"arn:aws:iam::{role}:role/action-platform/ActionPlatformDeploy"

    app = options.app or ctx.env.get("AP_APP") or os.environ.get("AP_APP", "")
    parts = app.strip("/").split("/")

    if len(parts) != 3 or not all(parts):
        raise DeployError(
            f"the organization's AWS account is connected, but the app is not known as <org>/<project>/<app> (got {app!r}): deploy from the platform"
        )

    return Connected(role=role, prefix=aws_prefix(*parts))
