"""Amplify Hosting through `aws amplify`: the app and the scope's branch, manual deployments and their jobs."""

from __future__ import annotations

import json
import time
from dataclasses import dataclass
from urllib import error, request

from action_platform.core.exception import DeployError
from apx_aws_lambda import shell

DONE = ("SUCCEED", "FAILED", "CANCELLED")
BUSY = ("PENDING", "PROVISIONING", "RUNNING", "CANCELLING")
POLL = 5
TIMEOUT = 900
HISTORY = "action-platform versions:"
KEPT = 10


@dataclass(frozen=True)
class App:
    id: str
    name: str
    domain: str
    arn: str = ""


@dataclass(frozen=True)
class Branch:
    name: str
    display: str
    description: str
    arn: str = ""

    @property
    def versions(self) -> list[str]:
        """The versions deployed here, newest first, as the target records them after the branch's own line."""
        _, found, versions = self.description.partition(HISTORY)

        return versions.split() if found else []


class Hosting:
    def __init__(
        self, region: str, env: dict[str, str] | None, sleep=time.sleep
    ) -> None:
        self.region = region
        self.env = env
        self.sleep = sleep

    def aws(self, *args: str) -> dict:
        return shell.aws("amplify", *args, region=self.region, env=self.env)

    def find_app(self, name: str) -> App | None:
        token = ""

        while True:
            data = self.aws("list-apps", *(["--next-token", token] if token else []))

            for row in data.get("apps") or []:
                if row.get("name") == name:
                    return app_of(row)

            token = data.get("nextToken") or ""

            if not token:
                return None

    def create_app(self, name: str, tags: dict[str, str], description: str) -> App:
        args = ["create-app", "--name", name, "--platform", "WEB"]

        if tags:
            args += ["--tags", json.dumps(tags)]

        if description:
            args += ["--description", description]

        return app_of(self.aws(*args).get("app") or {})

    def label(self, arn: str, tags: dict[str, str]) -> None:
        """`tags` set on the app or branch at `arn`, as they are at this deploy."""
        if arn and tags:
            self.aws("tag-resource", "--resource-arn", arn, "--tags", json.dumps(tags))

    def describe_app(self, app: App, description: str) -> None:
        if description:
            self.aws("update-app", "--app-id", app.id, "--description", description)

    def branch(self, app: App, name: str) -> Branch | None:
        for row in self.aws("list-branches", "--app-id", app.id).get("branches") or []:
            if row.get("branchName") == name:
                return branch_of(row)

        return None

    def create_branch(
        self, app: App, name: str, stage: str, tags: dict[str, str]
    ) -> Branch:
        args = [
            "create-branch",
            "--app-id",
            app.id,
            "--branch-name",
            name,
            "--stage",
            stage,
        ]

        if tags:
            args += ["--tags", json.dumps(tags)]

        return branch_of(self.aws(*args).get("branch") or {})

    def record(self, app: App, branch: Branch, version: str, line: str) -> None:
        """The branch's description: its own `line`, then the versions deployed here, newest first."""
        kept = [version, *[v for v in branch.versions if v != version]][:KEPT]
        history = f"{HISTORY} {' '.join(kept)}"
        self.aws(
            "update-branch",
            "--app-id",
            app.id,
            "--branch-name",
            branch.name,
            "--description",
            f"{line}\n{history}" if line else history,
        )

    def jobs(self, app: App, branch: str) -> list[dict]:
        return (
            self.aws(
                "list-jobs",
                "--app-id",
                app.id,
                "--branch-name",
                branch,
                "--max-results",
                "5",
            ).get("jobSummaries")
            or []
        )

    def running(self, app: App, branch: str) -> dict | None:
        return next(
            (j for j in self.jobs(app, branch) if j.get("status") in BUSY), None
        )

    def publish(self, app: App, branch: str, archive: bytes) -> str:
        """A manual deployment of `archive` on `branch`; the job id."""
        created = self.aws(
            "create-deployment", "--app-id", app.id, "--branch-name", branch
        )
        job, url = created.get("jobId"), created.get("zipUploadUrl")

        if not job or not url:
            raise DeployError(f"create-deployment gave no upload url: {created}")

        upload(url, archive)
        self.aws(
            "start-deployment",
            "--app-id",
            app.id,
            "--branch-name",
            branch,
            "--job-id",
            job,
        )

        return job

    def wait(self, app: App, branch: str, job: str, timeout: int = TIMEOUT) -> dict:
        """The job once it is done; raises DeployError when it is still running after `timeout` seconds."""
        waited = 0

        while True:
            data = (
                self.aws(
                    "get-job",
                    "--app-id",
                    app.id,
                    "--branch-name",
                    branch,
                    "--job-id",
                    job,
                ).get("job")
                or {}
            )

            if (data.get("summary") or {}).get("status") in DONE:
                return data

            if waited >= timeout:
                raise DeployError(
                    f"Amplify job {job} on {branch} still running after {timeout}s"
                )

            self.sleep(POLL)
            waited += POLL

    def delete_branch(self, app: App, branch: str) -> None:
        self.aws("delete-branch", "--app-id", app.id, "--branch-name", branch)

    def branches(self, app: App) -> list[str]:
        return [
            b.get("branchName", "")
            for b in self.aws("list-branches", "--app-id", app.id).get("branches") or []
        ]

    def delete_app(self, app: App) -> None:
        self.aws("delete-app", "--app-id", app.id)

    def domains(self, app: App) -> list[dict]:
        return (
            self.aws("list-domain-associations", "--app-id", app.id).get(
                "domainAssociations"
            )
            or []
        )


def app_of(row: dict) -> App:
    if not row.get("appId"):
        raise DeployError(f"Amplify answered no app: {row}")

    return App(
        id=row["appId"],
        name=row.get("name", ""),
        domain=row.get("defaultDomain", ""),
        arn=row.get("appArn", ""),
    )


def branch_of(row: dict) -> Branch:
    name = row.get("branchName", "")

    return Branch(
        name=name,
        display=row.get("displayName") or name,
        description=row.get("description") or "",
        arn=row.get("branchArn", ""),
    )


def hostnames(associations: list[dict], branch: str, last: bool) -> list[str]:
    """The custom domains deleting `branch` takes down: the subdomains routed to it, or every domain of the app when it is the app's last branch."""
    if last:
        return [a["domainName"] for a in associations if a.get("domainName")]

    found = []

    for association in associations:
        for sub in association.get("subDomains") or []:
            setting = sub.get("subDomainSetting") or {}

            if setting.get("branchName") == branch:
                prefix = setting.get("prefix") or ""
                domain = association.get("domainName", "")
                found.append(f"{prefix}.{domain}" if prefix else domain)

    return found


def url_of(app: App, branch: Branch) -> str:
    return f"https://{branch.display}.{app.domain}"


def failure_of(job: dict) -> str:
    status = (job.get("summary") or {}).get("status", "")
    reasons = [
        f"{s.get('stepName')}: {s.get('statusReason') or s.get('status')}"
        for s in job.get("steps") or []
        if s.get("status") != "SUCCEED"
    ]

    return f"Amplify job {status}" + (f" ({'; '.join(reasons)})" if reasons else "")


def upload(url: str, body: bytes) -> None:
    req = request.Request(
        url, data=body, method="PUT", headers={"Content-Type": "application/zip"}
    )

    try:
        with request.urlopen(req, timeout=300) as response:
            if response.status >= 300:
                raise DeployError(f"the zip upload answered {response.status}")
    except error.URLError as e:
        raise DeployError(f"the zip upload failed: {e}") from e
