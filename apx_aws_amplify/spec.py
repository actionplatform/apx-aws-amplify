"""What one call is about, resolved once from the target's options and the context: the scope, the Amplify app and branch names, their labels, the region and, for a connected account, the app's prefix and deploy role. Nothing here talks to AWS."""

from __future__ import annotations

import os
import re
from dataclasses import dataclass
from pathlib import Path

from action_platform.core.context import Context
from action_platform.core.exception import DeployError
from apx_aws_lambda.labels import PREFIX_TAG, Labels
from apx_aws_lambda.naming import AppRef, Limit, scoped
from apx_aws_lambda.spec import (
    Connected,
    Disk,
    Files,
    connected_account,
    ref_in,
    repository_in,
)

__all__ = ["PREFIX_TAG", "Options", "Spec"]

ROLE_ENV = ("AP_AWS_AMPLIFY_ROLE_ARN", "AP_AWS_LAMBDA_ROLE_ARN")
DEFAULT_REGION = "us-east-1"
BRANCH = re.compile(r"[^A-Za-z0-9_.\-/]")
AMPLIFY_LIMITS = (Limit("Amplify app name", 255),)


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
    ref: AppRef | None = None

    @classmethod
    def of(cls, ctx: Context, options: Options) -> Spec:
        return cls(
            context=ctx,
            files=getattr(ctx, "files", None) or Disk(ctx.repo_root),
            scope=ctx.stage or "dev",
            version=ctx.next_version,
            options=options,
            connected=_connected(ctx, options),
            ref=ref_in(ctx, options.app),
        )

    @property
    def root(self) -> Path:
        return self.context.repo_root

    @property
    def region(self) -> str:
        return self.options.region

    @property
    def app_name(self) -> str:
        """The Amplify app: `ap-<org>--<app>--<scope>` in a connected account, or the app's old prefix an app made before keeps, else `name`."""
        if self.connected:
            naming = self.connected.naming

            return (
                naming.value
                if naming.legacy
                else scoped(naming, self.scope, AMPLIFY_LIMITS)
            )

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
    def labels(self) -> Labels:
        return Labels(
            ref=self.ref,
            name=self.app_name,
            scope=self.scope,
            release=self.version,
            repository=repository_in(self.context),
            prefix=self.connected.prefix if self.connected else "",
        )

    @property
    def tags(self) -> dict[str, str]:
        """The labels for a deploy the platform names; none for an app named under `[deploy]` alone."""
        if not self.ref and not self.connected:
            return {}

        return self.labels.tags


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

    return connected_account(ctx, role, options.app) if role else None
