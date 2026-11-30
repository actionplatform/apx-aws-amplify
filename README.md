# apx-aws-amplify

AWS Amplify Hosting for [Action Platform](https://github.com/actionplatform/action-platform): the `aws/amplify` deploy target.

The platform builds the release itself and publishes it as an Amplify manual deployment, one Amplify app per platform app and one branch per scope. Amplify never connects to the repository and never builds it; no access key is stored anywhere.

## Contents

- [What it does](#what-it-does)
- [Runtime](#runtime)
- [Install](#install)
- [Connect the AWS account](#connect-the-aws-account)
- [The repository](#the-repository)
- [Deploy](#deploy)
- [Readiness](#readiness)
- [Rollback, diagnose, delete](#rollback-diagnose-delete)
- [Options](#options)
- [Limits](#limits)
- [Development](#development)

## What it does

| Step | What happens |
|---|---|
| build | `amplify.yml`'s `preBuild` and `build` commands run in one shell (`set -e`) where the deploy runs, at the release tag. `nvm use` is skipped: the worker's Node is used. The build gets no AWS credentials and none of the platform's connection options |
| package | the files under `artifacts.baseDirectory` that match `artifacts.files` are zipped |
| publish | `CreateDeployment`, the zip uploaded to the url Amplify returns, `StartDeployment` |
| verify | the job is followed until it is `SUCCEED`, then `https://<scope>.<app id>.amplifyapp.com` + `health` has to answer 2xx (retried for a minute) |
| record | the branch's description is its own line, then the last 10 versions deployed there, newest first; rollback reads them |

## Runtime

The Node versions aws/amplify accepts as `[project] runtime` in platform.toml are `nodejs22.x`, `nodejs24.x` and `nodejs26.x`, each with its end of life (`AmplifyTarget.runtimes`); the platform offers them in the app's Settings › Runtime and checks the setting against the version `.nvmrc` or `engines.node` declares. Changing it rewrites amplify.yml's `nvm use` to the version's major (`pin_runtime`).

## Install

On the platform: Admin → Plugins → install `aws-amplify`. On a machine:

```bash
action-platform plugin install aws-amplify
```

It depends on [apx-aws-lambda](https://github.com/actionplatform/apx-aws-lambda) 1.8.0 or later, whose connect stack and credentials it reuses.

## Connect the AWS account

The account is the one the apx-aws-lambda connect stack connects: Connect → Deploy → AWS Amplify → Configure → **Connect AWS** runs the same command, and **AWS account ID** takes the same 12 digits. An organization that already connected AWS Lambda pastes the same ID; the target also falls back to the AWS Lambda connection when the AWS Amplify one is empty.

The connect stack must be `TemplateVersion` 3 or later (apx-aws-lambda 1.8.0): that version lets the deploy role create Amplify apps and branches tagged with the app's `action-platform:prefix` and run their deployments. An older stack fails the `aws.permissions` check; run **Connect AWS** again to update it. `TemplateVersion` 4 (apx-aws-lambda 1.11.0) lets a deploy retag only the apps and branches that already carry its prefix.

Credentials, in order:

1. `role_arn` under `[deploy]`: that role, assumed with the platform's OIDC token.
2. The organization's connected account (`AP_AWS_AMPLIFY_ROLE_ARN`, else `AP_AWS_LAMBDA_ROLE_ARN`, with `AP_APP`): the connect stack's deploy role, scoped to the app by the token's session tag.
3. Neither: the AWS CLI's own chain (profile, SSO, instance role).

## The repository

Apply the `aws/amplify` overlay (Configuration → Deploy target, or `action-platform cloud set aws/amplify`). It brings `amplify.yml` and `customHttp.yml`; the target reads `amplify.yml` from the release tag:

```yaml
version: 1
frontend:
  phases:
    preBuild:
      commands:
        - npm ci
    build:
      commands:
        - npm run build
  artifacts:
    baseDirectory: build
    files:
      - '**/*'
```

`platform.toml`:

```toml
[deploy]
target = "aws/amplify"
```

## Deploy

A deploy of release `v1.2.0` to scope `test` of `acme/shop/web` on a connected account:

- Amplify app `ap-acme--web--test` (platform `WEB`): `ap-<org>--<app>--<scope>`, every slug whole and the project left out, the `--` keeping one app's names from starting another's (apx-aws-lambda's naming), created on the first deploy. A name over the Amplify app name limit (255) is refused. An app made before keeps its name, `ap-acme-shop-web`: for it the platform signs the old prefix, and the target takes the name from that tag.
- Branch `test` (stage `DEVELOPMENT`; `PRODUCTION` for scope `prod`), created on the first deploy to that scope.
- Tags on the app and the branch, set on creation and again on every deploy: `Name`, `action-platform:organization`, `:project`, `:app`, `:scope`, `:release` (the version deployed), `:repository`, `:managed-by=action-platform` and `:prefix` (`ap-acme--web-`, the session tag the deploy role scopes Amplify by). Description `web (shop) · test · managed by Action Platform` on the app, and as the first line of the branch's.
- The build, the zip and the manual deployment above. The deploy fails when a job is already running on the branch, when the job ends `FAILED` or `CANCELLED` (the failed step's reason is the error), or when the url does not answer.
- Result url: `https://test.<app id>.amplifyapp.com`.

## Readiness

| Check | Fails when |
|---|---|
| `overlay.buildspec` | `amplify.yml` is missing at the release, is not valid YAML, or has no `frontend.artifacts.baseDirectory` |
| `overlay.static` | `package.json` depends on a Node HTTP server (express, fastify, koa, hapi, nest, hono): Amplify serves a manual deployment as static files only, so the app never runs there |
| `build.tools` | a command the build runs is not installed where the deploy runs |
| `aws.credentials` | the deploy role cannot be assumed |
| `aws.permissions` | the deploy role, simulated with the app's prefix as principal, request and resource tag, may not create the app or branch or run a deployment |
| `amplify.branch` | Amplify cannot be read, or a job is running on the scope's branch |

## Rollback, diagnose, delete

- **Rollback** without a version builds the previous version recorded on the branch again from its git tag (same shape as the release tag: `v1.1.0`, `web/v1.1.0`) and publishes it; with a version, that one. It needs the repository's git history where the rollback runs, and fails with the reason when the tag cannot be read. Amplify keeps no earlier manual deployment to switch back to.
- **Diagnose**: the branch's last job status, the version deployed, the url.
- **Delete**: the scope's branch; the app too once no branch is left.

## Options

| `[deploy]` key | Default | |
|---|---|---|
| `region` | `AWS_REGION`, else `us-east-1` | |
| `role_arn` | | a role of your own instead of the connected account |
| `name` | `ap-<org>--<app>--<scope>` | the Amplify app's name without a connected account |
| `buildspec` | `amplify.yml` | |
| `health` | `/` | path asked after the deploy; empty skips it |
| `session_name` | `action-platform` | |

## Limits

- Static builds only. Manual deployments do not run server-side code, whatever the app's platform (`WEB_COMPUTE` included); an Express or other Node server belongs on `aws/lambda` or `docker`.
- AWS has no tag condition for Amplify deployments and jobs: the connect stack allows `CreateDeployment`, `StartDeployment`, `ListJobs` and `GetJob` on any branch of the account, while apps and branches are scoped by the prefix tag.
- One frontend per repository: an `amplify.yml` with `applications` (a monorepo) is refused.

## Development

```bash
pip install -e ".[dev]"
ruff check . && ruff format --check .
pytest -q
```

Releases: `action-platform release minor|patch` tags `vX.Y.Z`; the GitHub release publishes to PyPI.
