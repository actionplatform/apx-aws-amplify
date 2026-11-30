"""The target drives `aws amplify` through a fake `aws`; the build runs for real in a temporary repository."""

import base64
import json
import subprocess
import unittest
import zipfile
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock

from action_platform.core.context import Context
from action_platform.core.exception import DeployError
from apx_aws_lambda import health, shell

from apx_aws_amplify import AwsAmplifyPlugin, buildspec, hosting
from apx_aws_amplify.spec import Options, Spec
from apx_aws_amplify.target import AmplifyTarget, tag_of

AMPLIFY_YML = """version: 1
frontend:
  phases:
    preBuild:
      commands:
        - nvm use
        - mkdir -p out
    build:
      commands:
        - echo "<h1>{version}</h1>" > out/index.html
  artifacts:
    baseDirectory: out
    files:
      - '**/*'
"""
ROLE = "arn:aws:iam::123456789012:role/action-platform/ActionPlatformDeploy"
PREFIX = "ap-acme--web-"
APP = "ap-acme--web--test"
LEGACY = "ap-acme-shop-web"
LINE = "web (shop) · test · managed by Action Platform"
TAGS = {
    "Name": APP,
    "action-platform:managed-by": "action-platform",
    "action-platform:release": "1.0.0",
    "action-platform:scope": "test",
    "action-platform:organization": "acme",
    "action-platform:project": "shop",
    "action-platform:app": "web",
    "action-platform:prefix": PREFIX,
}
CREDS = {
    "Credentials": {
        "AccessKeyId": "AK",
        "SecretAccessKey": "SK",
        "SessionToken": "ST",
    }
}


def token(prefix: str) -> str:
    body = {
        "https://aws.amazon.com/tags": {
            "principal_tags": {"action-platform:prefix": [prefix]}
        }
    }
    encoded = base64.urlsafe_b64encode(json.dumps(body).encode()).decode().rstrip("=")

    return f"e30.{encoded}.sig"


class FakeAmplify:
    def __init__(
        self,
        job_status="SUCCEED",
        app=False,
        branch=False,
        versions="",
        name=APP,
        domains=(),
        others=(),
    ):
        self.calls: list[list[str]] = []
        self.job_status = job_status
        self.app = app
        self.branch = branch
        self.versions = versions
        self.name = name
        self.domains = list(domains)
        self.others = [{"branchName": b} for b in others]

    def __call__(self, args, cwd=None, env=None):
        args = [a for a in args[1:] if a not in ("--output", "json")]
        self.calls.append(args)
        return json.dumps(self.answer(args))

    def answer(self, args):
        key = " ".join(args[:2])
        app = {
            "appId": "d123",
            "name": self.name,
            "defaultDomain": "d123.amplifyapp.com",
            "appArn": "arn:aws:amplify:us-east-1:1:apps/d123",
        }
        branch = {
            "branchName": "test",
            "displayName": "test",
            "description": self.versions,
            "branchArn": "arn:aws:amplify:us-east-1:1:apps/d123/branches/test",
        }

        if key == "sts assume-role-with-web-identity":
            return CREDS
        if key == "sts get-caller-identity":
            return {
                "Arn": "arn:aws:sts::123456789012:assumed-role/ActionPlatformDeploy/x",
                "Account": "123456789012",
            }
        if key == "amplify list-apps":
            return {"apps": [app] if self.app else []}
        if key == "amplify create-app":
            self.app = True
            return {"app": app}
        if key == "amplify get-branch":
            raise DeployError(
                "aws amplify failed: An error occurred (AccessDeniedException) when calling the GetBranch operation"
            )
        if key == "amplify create-branch":
            self.branch = True
            return {"branch": branch}
        if key == "amplify list-jobs":
            return {"jobSummaries": [{"jobId": "1", "status": "SUCCEED"}]}
        if key == "amplify create-deployment":
            return {"jobId": "2", "zipUploadUrl": "https://upload.example/zip"}
        if key == "amplify get-job":
            return {
                "job": {
                    "summary": {"status": self.job_status},
                    "steps": [
                        {
                            "stepName": "DEPLOY",
                            "status": self.job_status,
                            "statusReason": "bad zip",
                        }
                    ],
                }
            }
        if key == "amplify list-branches":
            return {"branches": ([branch] if self.branch else []) + self.others}
        if key == "amplify list-domain-associations":
            return {"domainAssociations": self.domains}
        if key == "iam simulate-principal-policy":
            return {
                "EvaluationResults": [
                    {"EvalActionName": "a", "EvalDecision": "allowed"}
                ]
            }

        return {}

    def of(self, key):
        return [c for c in self.calls if " ".join(c[:2]) == key]


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        (self.root / "amplify.yml").write_text(AMPLIFY_YML.format(version="1.0.0"))
        self.uploads: list[bytes] = []

        for patcher in (
            mock.patch.object(health, "get", lambda url: 200),
            mock.patch.object(
                hosting, "upload", lambda url, body: self.uploads.append(body)
            ),
            mock.patch.object(
                shell, "require", lambda tool, hint: [f"/usr/bin/{tool}"]
            ),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)

    def run_with(self, fake):
        return mock.patch.object(shell, "run", fake)

    def ctx(self, stage="test", version="1.0.0", tagged="", **env):
        return Context(
            repo_root=self.root,
            next_version=version,
            stage=stage,
            tag=f"v{version}",
            env={
                "AP_AWS_LAMBDA_ROLE_ARN": "123456789012",
                "AP_APP": "acme/shop/web",
                **env,
            },
            identity=lambda audience: token(tagged) if tagged else "token",
        )

    def zipped(self):
        return zipfile.ZipFile(BytesIO(self.uploads[-1])).namelist()


class DeployTest(Base):
    def test_a_first_deploy_creates_the_tagged_app_and_branch_and_publishes_the_build(
        self,
    ):
        fake = FakeAmplify()

        with self.run_with(fake):
            result = AmplifyTarget().deploy(self.ctx())

        self.assertTrue(result.ok, result.error)
        self.assertEqual(result.url, "https://test.d123.amplifyapp.com")
        create_app = fake.of("amplify create-app")[0]
        self.assertEqual(create_app[create_app.index("--name") + 1], APP)
        self.assertEqual(json.loads(create_app[create_app.index("--tags") + 1]), TAGS)
        self.assertEqual(create_app[create_app.index("--description") + 1], LINE)
        create_branch = fake.of("amplify create-branch")[0]
        self.assertIn("DEVELOPMENT", create_branch)
        self.assertEqual(
            json.loads(create_branch[create_branch.index("--tags") + 1]), TAGS
        )
        self.assertEqual(self.zipped(), ["index.html"])
        self.assertTrue(fake.of("amplify start-deployment"))
        update = fake.of("amplify update-branch")[0]
        self.assertEqual(
            update[update.index("--description") + 1],
            f"{LINE}\naction-platform versions: 1.0.0",
        )
        self.assertFalse(fake.of("amplify tag-resource"))
        self.assertIn(ROLE, fake.of("sts assume-role-with-web-identity")[0])

    def test_every_deploy_labels_the_app_and_branch_again(self):
        fake = FakeAmplify(
            app=True, branch=True, versions=f"{LINE}\naction-platform versions: 0.9.0"
        )

        with self.run_with(fake):
            AmplifyTarget().deploy(
                self.ctx(AP_REPOSITORY="https://github.com/acme/web")
            )

        tagged = {
            c[c.index("--resource-arn") + 1]: c for c in fake.of("amplify tag-resource")
        }
        self.assertEqual(
            set(tagged),
            {
                "arn:aws:amplify:us-east-1:1:apps/d123",
                "arn:aws:amplify:us-east-1:1:apps/d123/branches/test",
            },
        )

        for call in tagged.values():
            self.assertEqual(
                json.loads(call[call.index("--tags") + 1]),
                {**TAGS, "action-platform:repository": "https://github.com/acme/web"},
            )

        app = fake.of("amplify update-app")[0]
        self.assertEqual(app[app.index("--description") + 1], LINE)
        update = fake.of("amplify update-branch")[0]
        self.assertEqual(
            update[update.index("--description") + 1],
            f"{LINE}\naction-platform versions: 1.0.0 0.9.0",
        )

    def test_an_app_made_before_keeps_its_name(self):
        fake = FakeAmplify(app=True, branch=True, name=LEGACY)

        with self.run_with(fake):
            result = AmplifyTarget().deploy(self.ctx(tagged=LEGACY))

        self.assertTrue(result.ok, result.error)
        self.assertFalse(fake.of("amplify create-app"))
        tagged = fake.of("amplify tag-resource")[0]
        tags = json.loads(tagged[tagged.index("--tags") + 1])
        self.assertEqual(tags["Name"], LEGACY)
        self.assertEqual(tags["action-platform:prefix"], LEGACY)

    def test_a_failed_job_is_a_failed_deploy_with_the_step_reason(self):
        fake = FakeAmplify(job_status="FAILED", app=True, branch=True)

        with self.run_with(fake):
            result = AmplifyTarget().deploy(self.ctx())

        self.assertFalse(result.ok)
        self.assertIn("DEPLOY: bad zip", result.error)
        self.assertFalse(fake.of("amplify update-branch"))

    def test_a_url_that_does_not_answer_fails_the_deploy(self):
        fake = FakeAmplify(app=True, branch=True)

        with (
            self.run_with(fake),
            mock.patch.object(health, "get", lambda url: 404),
            mock.patch("time.sleep"),
        ):
            result = AmplifyTarget().deploy(self.ctx())

        self.assertFalse(result.ok)
        self.assertIn("answered 404", result.error)

    def test_a_build_that_writes_elsewhere_says_so(self):
        (self.root / "amplify.yml").write_text(
            AMPLIFY_YML.format(version="1").replace(
                "baseDirectory: out", "baseDirectory: build"
            )
        )

        with self.run_with(FakeAmplify(app=True, branch=True)):
            with self.assertRaisesRegex(
                DeployError, "baseDirectory build/ is not there"
            ):
                AmplifyTarget().deploy(self.ctx())


class RollbackTest(Base):
    def test_it_rebuilds_the_previous_recorded_version_from_its_tag(self):
        git = ["git", "-C", str(self.root)]
        subprocess.run([*git, "init", "-q"], check=True)
        subprocess.run([*git, "add", "amplify.yml"], check=True)
        subprocess.run(
            [
                *git,
                "-c",
                "user.name=t",
                "-c",
                "user.email=t@t",
                "-c",
                "core.hooksPath=/dev/null",
                "commit",
                "-qm",
                "c",
            ],
            check=True,
        )
        subprocess.run([*git, "tag", "v0.9.0"], check=True)
        fake = FakeAmplify(
            app=True, branch=True, versions="action-platform versions: 1.0.0 0.9.0"
        )

        with self.run_with(fake):
            AmplifyTarget().rollback(self.ctx(version="1.0.0"))

        self.assertEqual(self.zipped(), ["index.html"])
        update = fake.of("amplify update-branch")[0]
        self.assertEqual(
            update[update.index("--description") + 1],
            f"{LINE}\naction-platform versions: 0.9.0 1.0.0",
        )

    def test_nothing_recorded_before_refuses(self):
        fake = FakeAmplify(
            app=True, branch=True, versions="action-platform versions: 1.0.0"
        )

        with (
            self.run_with(fake),
            self.assertRaisesRegex(DeployError, "no earlier version"),
        ):
            AmplifyTarget().rollback(self.ctx())

    def test_the_tag_keeps_the_shape_of_the_release_tag(self):
        self.assertEqual(tag_of("web/v1.2.0", "1.1.0"), "web/v1.1.0")
        self.assertEqual(tag_of("", "1.1.0"), "v1.1.0")


SHOP = {
    "domainName": "shop.example.com",
    "subDomains": [
        {"subDomainSetting": {"prefix": "", "branchName": "prod"}},
        {"subDomainSetting": {"prefix": "test", "branchName": "test"}},
    ],
}
DOCS = {
    "domainName": "docs.example.com",
    "subDomains": [{"subDomainSetting": {"prefix": "", "branchName": "prod"}}],
}


class DiagnoseTest(Base):
    def diagnose(self, fake):
        with self.run_with(fake):
            return AmplifyTarget().diagnose(self.ctx(tagged=LEGACY))

    def test_it_names_the_subdomains_routed_to_the_scope_branch(self):
        fake = FakeAmplify(
            app=True, branch=True, name=LEGACY, domains=[SHOP, DOCS], others=["prod"]
        )

        found = self.diagnose(fake)

        self.assertEqual(found.details["domains"], "test.shop.example.com")
        (listed,) = fake.of("amplify list-domain-associations")
        self.assertEqual(listed[listed.index("--app-id") + 1], "d123")

    def test_the_last_branch_takes_every_domain_of_the_app_down(self):
        fake = FakeAmplify(app=True, branch=True, name=LEGACY, domains=[SHOP, DOCS])

        found = self.diagnose(fake)

        self.assertEqual(found.details["domains"], "shop.example.com,docs.example.com")

    def test_a_branch_without_domains_reports_none(self):
        fake = FakeAmplify(app=True, branch=True, name=LEGACY, others=["prod"])

        self.assertEqual(self.diagnose(fake).details["domains"], "")

    def test_domains_it_may_not_read_are_left_out_and_the_rest_reported(self):
        fake = FakeAmplify(app=True, branch=True, name=LEGACY)
        answer = fake.answer

        def denied(args):
            if args[:2] == ["amplify", "list-domain-associations"]:
                raise DeployError("AccessDeniedException: ListDomainAssociations")

            return answer(args)

        fake.answer = denied

        found = self.diagnose(fake)

        self.assertEqual(found.details["app"], "d123")
        self.assertNotIn("domains", found.details)

    def test_a_missing_app_reports_no_domains(self):
        found = self.diagnose(FakeAmplify(name=LEGACY))

        self.assertEqual(found.status, "missing")
        self.assertNotIn("domains", found.details)
        self.assertNotIn("resources", found.details)

    def test_it_reports_the_branch_deleting_the_scope_removes(self):
        fake = FakeAmplify(app=True, branch=True, name=LEGACY, others=["prod"])

        self.assertEqual(
            self.diagnose(fake).details["resources"], "AWS::Amplify::Branch"
        )

    def test_the_last_branch_takes_the_app_with_it(self):
        fake = FakeAmplify(app=True, branch=True, name=LEGACY)

        self.assertEqual(
            self.diagnose(fake).details["resources"],
            "AWS::Amplify::App,AWS::Amplify::Branch",
        )


class ReadinessTest(Base):
    def checks(self, fake):
        with self.run_with(fake):
            return {c.id: c for c in AmplifyTarget().readiness(self.ctx())}

    def test_without_the_overlay_it_asks_to_apply_it(self):
        (self.root / "amplify.yml").unlink()
        checks = self.checks(FakeAmplify())

        self.assertFalse(checks["overlay.buildspec"].ok)
        self.assertIn("aws/amplify overlay", checks["overlay.buildspec"].fix)
        self.assertEqual(list(checks), ["overlay.buildspec"])

    def test_a_server_app_is_refused_before_it_is_built(self):
        (self.root / "package.json").write_text(
            json.dumps({"dependencies": {"express": "^5"}})
        )
        checks = self.checks(FakeAmplify())

        self.assertFalse(checks["overlay.static"].ok)
        self.assertIn("express", checks["overlay.static"].detail)
        self.assertIn("aws/lambda or docker", checks["overlay.static"].fix)

    def test_a_ready_deploy_passes_every_check(self):
        checks = self.checks(FakeAmplify(app=True, branch=True))

        self.assertEqual(
            list(checks),
            [
                "overlay.buildspec",
                "overlay.static",
                "build.tools",
                "aws.credentials",
                "aws.permissions",
                "amplify.branch",
            ],
        )
        self.assertTrue(all(c.ok for c in checks.values()), checks)
        self.assertEqual(
            checks["amplify.branch"].detail, "https://test.d123.amplifyapp.com"
        )

    def test_a_running_job_blocks(self):
        fake = FakeAmplify(app=True, branch=True)
        original = fake.answer

        def answer(args):
            if args[:2] == ["amplify", "list-jobs"]:
                return {"jobSummaries": [{"jobId": "7", "status": "RUNNING"}]}
            return original(args)

        fake.answer = answer
        checks = self.checks(fake)

        self.assertFalse(checks["amplify.branch"].ok)
        self.assertIn("job 7 is RUNNING", checks["amplify.branch"].detail)

    def test_the_permissions_are_simulated_with_the_prefix_as_every_tag(self):
        fake = FakeAmplify(app=True, branch=True)
        self.checks(fake)
        simulated = fake.of("iam simulate-principal-policy")[0]

        for key in ("aws:PrincipalTag", "aws:RequestTag", "aws:ResourceTag"):
            self.assertIn(
                f"ContextKeyName={key}/action-platform:prefix,ContextKeyValues={PREFIX},ContextKeyType=string",
                simulated,
            )


class SpecTest(unittest.TestCase):
    def test_the_amplify_connection_wins_over_the_lambda_one(self):
        ctx = Context(
            repo_root=Path("."),
            stage="prod",
            env={
                "AP_AWS_AMPLIFY_ROLE_ARN": "111111111111",
                "AP_AWS_LAMBDA_ROLE_ARN": "222222222222",
                "AP_APP": "acme/shop/web",
            },
        )
        spec = Spec.of(ctx, Options())

        self.assertEqual(spec.connected.role.split(":")[4], "111111111111")
        self.assertEqual(spec.app_name, "ap-acme--web--prod")
        self.assertEqual(spec.stage, "PRODUCTION")

    def test_a_name_over_the_amplify_limit_is_refused(self):
        ctx = Context(
            repo_root=Path("."),
            stage="s" * 250,
            env={"AP_AWS_LAMBDA_ROLE_ARN": "222222222222", "AP_APP": "acme/shop/web"},
        )

        with self.assertRaisesRegex(DeployError, "Amplify app name limit of 255"):
            Spec.of(ctx, Options()).app_name

    def test_without_a_connection_the_name_comes_from_deploy(self):
        with mock.patch.dict("os.environ", {}, clear=True):
            spec = Spec.of(
                Context(repo_root=Path("."), stage="dev"), Options(name="site")
            )

        self.assertIsNone(spec.connected)
        self.assertEqual(spec.app_name, "site")
        self.assertEqual(spec.tags, {})


class BuildspecTest(unittest.TestCase):
    def test_nvm_is_skipped_and_the_phases_run_in_order(self):
        spec = buildspec.Buildspec.parse(AMPLIFY_YML)

        self.assertEqual(spec.runnable[0], "mkdir -p out")
        self.assertEqual(spec.base, "out")
        self.assertEqual(spec.tools, ["echo", "mkdir"])

    def test_the_build_gets_no_aws_credentials_or_connection_options(self):
        with mock.patch.dict(
            "os.environ",
            {
                "AWS_SECRET_ACCESS_KEY": "x",
                "AP_AWS_LAMBDA_ROLE_ARN": "y",
                "PATH": "/bin",
            },
            clear=True,
        ):
            env = buildspec.build_env()

        self.assertEqual(env, {"PATH": "/bin", "CI": "true"})

    def test_patterns_pick_the_files(self):
        self.assertTrue(buildspec.matches("a/b.js", "**/*.js"))
        self.assertTrue(buildspec.matches("b.js", "**/*.js"))
        self.assertFalse(buildspec.matches("b.css", "**/*.js"))


class PluginTest(unittest.TestCase):
    def test_it_asks_for_the_same_account_as_aws_lambda(self):
        option = AwsAmplifyPlugin.options[0]

        self.assertEqual(option.key, "role_arn")
        self.assertIn("Organizations=$ORGS", option.action_copy)
