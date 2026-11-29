"""Readiness, one class per check, in the order the target runs them: the overlay at the release, what the build needs, the credentials, the deploy role's permissions, the app and the scope's branch."""

from __future__ import annotations

import shutil

from action_platform.core.context import Check
from action_platform.core.exception import DeployError
from apx_aws_lambda import shell
from apx_aws_lambda.abc import Access
from apx_aws_lambda.checks import role_of

from apx_aws_amplify.buildspec import Buildspec, server_of
from apx_aws_amplify.hosting import Hosting, url_of
from apx_aws_amplify.spec import PREFIX_TAG, Spec

OVERLAY = "apply the aws/amplify overlay: Configuration → Deploy target, or action-platform cloud set aws/amplify"
BUILTINS = {"cd", "export", "echo", "set", "source", ".", "test", "[", "true"}


class BuildspecCheck:
    id = "overlay.buildspec"

    def run(self, spec: Spec) -> tuple[Check, Buildspec | None]:
        text = spec.files.read_text(spec.options.buildspec)

        if text is None:
            return (
                Check(
                    self.id,
                    False,
                    f"{spec.options.buildspec} not found at {spec.version}",
                    fix=OVERLAY,
                ),
                None,
            )

        try:
            parsed = Buildspec.parse(text)
        except DeployError as e:
            return Check(
                self.id, False, str(e), fix=f"fix {spec.options.buildspec}"
            ), None

        return (
            Check(
                self.id,
                True,
                f"{len(parsed.runnable)} build commands, artifacts in {parsed.base}/",
            ),
            parsed,
        )


class StaticSiteCheck:
    """Amplify serves a manual deployment as static files; an app that answers HTTP from its own process never runs there."""

    id = "overlay.static"

    def run(self, spec: Spec) -> Check:
        server = server_of(spec.files.read_text("package.json"))

        if server:
            return Check(
                self.id,
                False,
                f"package.json depends on {server}, a server that has to run as a process; "
                "Amplify Hosting serves this deploy as static files only",
                fix="deploy this app with aws/lambda or docker; aws/amplify is for a static build",
            )

        return Check(self.id, True, "a static build")


class ToolsCheck:
    id = "build.tools"

    def run(self, spec: Spec, buildspec: Buildspec) -> Check:
        lacking = [
            t for t in buildspec.tools if t not in BUILTINS and not shutil.which(t)
        ]

        if lacking:
            return Check(
                self.id,
                False,
                f"the build runs {', '.join(lacking)}, not installed where the deploy runs",
                fix="install them on the worker, or change amplify.yml's commands",
            )

        return Check(self.id, True, ", ".join(buildspec.tools) or "no commands")


class CredentialsCheck:
    id = "aws.credentials"

    def __init__(self, access: Access) -> None:
        self.access = access
        self.identity: dict = {}

    def run(self, spec: Spec) -> Check:
        try:
            self.identity = shell.aws(
                "sts", "get-caller-identity", region=spec.region, env=self.access.env
            )
        except DeployError as e:
            return Check(
                self.id,
                False,
                str(e),
                fix="connect the AWS account under Settings › Plugins (AWS Amplify or AWS Lambda)",
            )

        return Check(self.id, True, self.identity.get("Arn", "credentials work"))


class PermissionsCheck:
    """The deploy role simulated against the calls a deploy makes, with the app's prefix as the principal, request and resource tag."""

    id = "aws.permissions"

    def __init__(self, access: Access, credentials: CredentialsCheck) -> None:
        self.access = access
        self.credentials = credentials

    def run(self, spec: Spec) -> Check | None:
        identity = self.credentials.identity
        role = self.access.deploy_role or role_of(identity.get("Arn", ""))

        if not role:
            return None

        account = identity.get("Account", "")
        apps = f"arn:aws:amplify:{spec.region}:{account}:apps/*"
        branch = f"{apps}/branches/{spec.branch}"
        wanted = [
            (["amplify:ListApps", "amplify:CreateApp"], ["*"]),
            (["amplify:GetApp", "amplify:GetBranch", "amplify:UpdateBranch"], [branch]),
            (["amplify:CreateBranch"], [branch]),
            (
                ["amplify:CreateDeployment", "amplify:StartDeployment"],
                [f"{branch}/deployments/*"],
            ),
            (["amplify:GetJob", "amplify:ListJobs"], [f"{branch}/jobs/*"]),
        ]
        context: list[str] = []

        if spec.connected:
            prefix = spec.connected.prefix
            context = [
                "--context-entries",
                *(
                    f"ContextKeyName={key}/{PREFIX_TAG},ContextKeyValues={prefix},ContextKeyType=string"
                    for key in ("aws:PrincipalTag", "aws:RequestTag", "aws:ResourceTag")
                ),
            ]

        denied: list[str] = []

        for actions, resources in wanted:
            try:
                data = shell.aws(
                    "iam",
                    "simulate-principal-policy",
                    "--policy-source-arn",
                    role,
                    "--action-names",
                    *actions,
                    "--resource-arns",
                    *resources,
                    *context,
                    env=self.access.env,
                )
            except DeployError as e:
                return Check(
                    self.id, True, f"not simulated: {str(e)[:200]}", severity="warning"
                )

            denied += [
                f"{row.get('EvalActionName')} on {row.get('EvalResourceName')}"
                for row in data.get("EvaluationResults") or []
                if row.get("EvalDecision") != "allowed"
            ]

        if denied:
            return Check(
                self.id,
                False,
                f"{role} may not: " + "; ".join(denied),
                fix="update the connect stack (apx-aws-lambda 1.8.0 or later grants Amplify Hosting): run Connect AWS again",
            )

        return Check(self.id, True, f"{role} may deploy to Amplify Hosting")


class AppCheck:
    id = "amplify.branch"

    def __init__(self, hosting: Hosting) -> None:
        self.hosting = hosting

    def run(self, spec: Spec) -> Check:
        try:
            name = spec.app_name
            app = self.hosting.find_app(name)

            if app is None:
                return Check(
                    self.id, True, f"no Amplify app {name} yet; the deploy creates it"
                )

            branch = self.hosting.branch(app, spec.branch)

            if branch is None:
                return Check(
                    self.id,
                    True,
                    f"{name} ({app.id}) has no branch {spec.branch} yet; the deploy creates it",
                )

            busy = self.hosting.running(app, spec.branch)
        except DeployError as e:
            return Check(
                self.id, False, str(e)[:500], fix="check the Amplify app in the console"
            )

        if busy:
            return Check(
                self.id,
                False,
                f"job {busy.get('jobId')} is {busy.get('status')} on {spec.branch}",
                fix="wait for it to finish, or stop it in the Amplify console",
            )

        return Check(self.id, True, url_of(app, branch))
