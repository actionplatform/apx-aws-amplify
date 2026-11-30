"""`aws/amplify`: one Amplify Hosting app per platform app, one branch per scope. Deploy = the overlay's amplify.yml commands run where the deploy runs, the artifacts zipped and published as a manual deployment, the job followed to SUCCEED and the branch's url asked to answer; rollback = the previous version built again from its tag and published the same way.

Credentials, in order: `role_arn` under `[deploy]`; the organization's connected account (the AWS Amplify or AWS Lambda connection with `AP_APP`), scoped to the app by the token's session tag; neither, the AWS CLI's own chain."""

from __future__ import annotations

import os
import subprocess
import tarfile
import tempfile
from pathlib import Path

from action_platform.abc import DeployTarget
from action_platform.core.context import Check, Context, DeployResult, Diagnosis
from action_platform.core.exception import DeployError
from action_platform.core.language_runtime import RuntimeVersion
from action_platform.runtime.logging import emit
from apx_aws_lambda import shell
from apx_aws_lambda.abc import Access, Health
from apx_aws_lambda.credentials import credentials_for
from apx_aws_lambda.health import HttpHealth

from apx_aws_amplify import buildspec
from apx_aws_amplify.checks import (
    AppCheck,
    BuildspecCheck,
    CredentialsCheck,
    PermissionsCheck,
    StaticSiteCheck,
    ToolsCheck,
)
from apx_aws_amplify.hosting import (
    App,
    Branch,
    Hosting,
    failure_of,
    hostnames,
    url_of,
)
from apx_aws_amplify.runtimes import pin, runtimes_of
from apx_aws_amplify.spec import DEFAULT_REGION, Options, Spec

AWS_HINT = "https://aws.amazon.com/cli/"
DELETED = ("AWS::Amplify::Branch",)
DELETED_WITH_THE_APP = ("AWS::Amplify::App", "AWS::Amplify::Branch")


class AmplifyTarget(DeployTarget):
    name = "aws/amplify"
    health: Health = HttpHealth()

    def __init__(
        self,
        region: str | None = None,
        role_arn: str | None = None,
        session_name: str = "action-platform",
        app: str | None = None,
        name: str | None = None,
        buildspec: str = "amplify.yml",
        health: str = "/",
        **_: object,
    ) -> None:
        self.options = Options(
            region=region
            or os.environ.get("AWS_REGION")
            or os.environ.get("AWS_DEFAULT_REGION")
            or DEFAULT_REGION,
            role_arn=role_arn or os.environ.get("AWS_ROLE_ARN"),
            session_name=session_name,
            app=app,
            name=name,
            buildspec=buildspec,
            health=health,
        )

    @classmethod
    def runtimes(cls, language: str) -> list[RuntimeVersion]:
        return runtimes_of(language)

    @classmethod
    def pin_runtime(cls, root: Path, runtime: str) -> list[str]:
        return pin(root, runtime)

    def spec(self, ctx: Context) -> Spec:
        return Spec.of(ctx, self.options)

    def access(self, ctx: Context, spec: Spec) -> Access:
        return credentials_for(ctx, spec).access(spec)

    def hosting(self, spec: Spec, access: Access) -> Hosting:
        return Hosting(spec.region, access.env)

    def preflight(self, ctx: Context) -> None:
        shell.require("aws", AWS_HINT)
        spec = self.spec(ctx)
        check, _ = BuildspecCheck().run(spec)

        if not check.ok:
            raise DeployError(f"{check.detail}: {check.fix}")

        spec.app_name
        shell.aws(
            "sts",
            "get-caller-identity",
            region=spec.region,
            env=self.access(ctx, spec).env,
        )

    def readiness(self, ctx: Context) -> list[Check]:
        spec = self.spec(ctx)
        found, parsed = BuildspecCheck().run(spec)
        checks = [found]

        if parsed is None:
            return checks

        checks.append(StaticSiteCheck().run(spec))

        if not ctx.observed:
            checks.append(ToolsCheck().run(spec, parsed))

        try:
            spec.app_name
            access = self.access(ctx, spec)
        except DeployError as e:
            return checks + [
                Check(
                    CredentialsCheck.id,
                    False,
                    str(e),
                    fix="connect the AWS account under Settings › Plugins (AWS Amplify or AWS Lambda)",
                )
            ]

        credentials = CredentialsCheck(access)
        checks.append(credentials.run(spec))

        if not checks[-1].ok:
            return checks

        permissions = PermissionsCheck(access, credentials).run(spec)

        if permissions is not None:
            checks.append(permissions)

        checks.append(AppCheck(self.hosting(spec, access)).run(spec))

        return checks

    def destination(self, spec: Spec, hosting: Hosting) -> tuple[App, Branch]:
        """The app and the scope's branch, created on the first deploy and labelled again on every one."""
        name = spec.app_name
        app = hosting.find_app(name)
        description = spec.labels.description if spec.tags else ""

        if app is None:
            emit(f"aws/amplify: creating the Amplify app {name}")
            app = hosting.create_app(name, spec.tags, description)
        else:
            hosting.label(app.arn, spec.tags)
            hosting.describe_app(app, description)

        branch = hosting.branch(app, spec.branch)

        if branch is None:
            emit(f"aws/amplify: creating the branch {spec.branch} on {app.id}")
            branch = hosting.create_branch(app, spec.branch, spec.stage, spec.tags)
        else:
            hosting.label(branch.arn, spec.tags)

        return app, branch

    def deploy(self, ctx: Context) -> DeployResult:
        spec = self.spec(ctx)

        return self.publish(spec, self.access(ctx, spec), spec.root, spec.version)

    def publish(
        self, spec: Spec, access: Access, root: Path, version: str
    ) -> DeployResult:
        text = (root / spec.options.buildspec).read_text(encoding="utf-8")
        parsed = buildspec.Buildspec.parse(text)
        hosting = self.hosting(spec, access)
        app, branch = self.destination(spec, hosting)
        busy = hosting.running(app, branch.name)

        if busy:
            raise DeployError(
                f"Amplify job {busy.get('jobId')} is {busy.get('status')} on {branch.name}: wait for it to finish"
            )

        out = buildspec.build(root, parsed)
        zipped = buildspec.archive(out, parsed.files)
        emit(f"aws/amplify: publishing {len(zipped)} bytes to {app.id}/{branch.name}")
        job_id = hosting.publish(app, branch.name, zipped)
        job = hosting.wait(app, branch.name, job_id)
        url = url_of(app, branch)

        if (job.get("summary") or {}).get("status") != "SUCCEED":
            reason = failure_of(job)
            emit(f"aws/amplify: {reason}")

            return DeployResult(
                ok=False, target=self.name, version=version, url=url, error=reason
            )

        if spec.options.health:
            unhealthy = self.health.answers(
                url.rstrip("/") + "/" + spec.options.health.lstrip("/")
            )

            if unhealthy:
                emit(f"aws/amplify: {unhealthy}")

                return DeployResult(
                    ok=False,
                    target=self.name,
                    version=version,
                    url=url,
                    error=unhealthy,
                )

        hosting.record(
            app, branch, version, spec.labels.description if spec.tags else ""
        )

        return DeployResult(
            ok=True, target=self.name, version=version, url=url, verified=True
        )

    def rollback(self, ctx: Context, to_version: str | None = None) -> None:
        spec = self.spec(ctx)
        access = self.access(ctx, spec)
        hosting = self.hosting(spec, access)
        app = hosting.find_app(spec.app_name)
        branch = hosting.branch(app, spec.branch) if app else None

        if app is None or branch is None:
            raise DeployError(f"nothing deployed to {spec.branch} to roll back")

        version = to_version or next(iter(branch.versions[1:]), None)

        if not version:
            raise DeployError(
                f"{spec.branch} has no earlier version recorded: deploy the one to go back to"
            )

        with tempfile.TemporaryDirectory(prefix="ap-amplify-") as tmp:
            root = Path(tmp)
            checkout(spec.root, tag_of(ctx.tag, version), root)
            result = self.publish(spec, access, root, version)

        if not result.ok:
            raise DeployError(f"rollback to {version} failed: {result.error}")

    def diagnose(self, ctx: Context) -> Diagnosis:
        spec = self.spec(ctx)
        hosting = self.hosting(spec, self.access(ctx, spec))
        app = hosting.find_app(spec.app_name)
        branch = hosting.branch(app, spec.branch) if app else None

        if app is None or branch is None:
            return Diagnosis(
                ok=False,
                target=self.name,
                status="missing",
                details={"app": spec.app_name, "branch": spec.branch},
            )

        last = next(iter(hosting.jobs(app, branch.name)), {})
        status = last.get("status", "")
        alone = hosting.branches(app) == [branch.name]
        details = {
            "app": app.id,
            "branch": branch.name,
            "job": str(last.get("jobId", "")),
            "resources": ",".join(DELETED_WITH_THE_APP if alone else DELETED),
        }

        try:
            details["domains"] = ",".join(
                hostnames(hosting.domains(app), branch.name, alone)
            )
        except DeployError as e:
            emit(f"aws/amplify: the domains of {app.id} are not readable: {e}")

        return Diagnosis(
            ok=status == "SUCCEED",
            target=self.name,
            status=status or "no deployment",
            version=next(iter(branch.versions), None),
            url=url_of(app, branch),
            details=details,
        )

    def delete(self, ctx: Context) -> None:
        """The scope's branch goes; the app too once it has no branch left."""
        spec = self.spec(ctx)
        hosting = self.hosting(spec, self.access(ctx, spec))
        app = hosting.find_app(spec.app_name)

        if app is None:
            return

        if hosting.branch(app, spec.branch) is not None:
            hosting.delete_branch(app, spec.branch)

        if not hosting.branches(app):
            hosting.delete_app(app)


def tag_of(current: str, version: str) -> str:
    """The release tag of `version`, in the shape of the one being deployed (`v1.2.3`, `web/v1.2.3`)."""
    if current and "v" in current:
        head = current[: current.rfind("v") + 1]

        return f"{head}{version}"

    return f"v{version}"


def checkout(repo: Path, tag: str, into: Path) -> None:
    """The files of `tag` from the repository's git history, extracted under `into`."""
    archive = into / "release.tar"

    try:
        subprocess.run(
            [
                "git",
                "-C",
                str(repo),
                "archive",
                "--format=tar",
                "-o",
                str(archive),
                tag,
            ],
            check=True,
            capture_output=True,
            text=True,
        )
    except (subprocess.CalledProcessError, FileNotFoundError) as e:
        detail = getattr(e, "stderr", "") or str(e)
        raise DeployError(
            f"cannot read {tag} from the repository to rebuild it: {detail.strip()[:300]}"
        ) from e

    with tarfile.open(archive) as tar:
        tar.extractall(into, filter="data")

    archive.unlink()
