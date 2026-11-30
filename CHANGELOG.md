# Changelog

## v1.4.0 — 2026-11-30

### Features
- **diagnose:** report the resources deleting the scope removes (#19)

### Build
- require apx-aws-lambda 3.0.0 for collision-free names (#18) (#21)

## v1.3.0 — 2026-11-30

### Features
- **diagnose:** report the custom domains deleting the scope's branch takes down (#15)

### Bug Fixes
- **diagnose:** leave the domains out when the account may not read them (#15)

## v1.2.0 — 2026-11-30

### Features
- **runtimes:** list the Node versions aws/amplify builds with and pin amplify.yml's nvm use (#12)

### Docs
- **readme:** the runtime setting (#12)

### Build
- **deps:** require action-platform 0.62.0, the first with the language runtime (#12)

## v1.1.1 — 2026-11-30

### Fixes
- **target:** the scope's branch is found through `ListBranches` on the app, which carries the `action-platform:prefix` tag; `GetBranch` on a branch not yet made was denied by the deploy role instead of answering NotFound, so the first deploy to a new scope failed (#8)

## v1.1.0 — 2026-11-30

### Features
- **target:** a new scope's Amplify app is `ap-<org>-<app>-<scope>`, every slug whole and the project left out; a name over the Amplify app name limit (255) is refused. An app made before keeps its name: the prefix the platform's token carries decides, through apx-aws-lambda's shared `naming` (#4)
- **labels:** the app and the branch carry `Name`, `action-platform:organization`, `:project`, `:app`, `:scope`, `:release`, `:repository`, `:managed-by` and `:prefix`, set on creation and again on every deploy; the description `<app> (<project>) · <scope> · managed by Action Platform` goes on the app and as the first line of the branch's, before the version history rollback reads (#4)

### Build
- requires apx-aws-lambda 1.11.0 (#4)

## v1.0.0 — 2026-11-29

### Features
- **target:** `aws/amplify` deploys a release tag to AWS Amplify Hosting: one app per platform app, tagged with its `action-platform:prefix`, one branch per scope. The overlay's `amplify.yml` builds on the platform, its artifacts are published as a manual deployment, the job is followed to `SUCCEED` and the branch's url has to answer (#1)
- **readiness:** the overlay at the tag, a static-site check that refuses Node server apps, the build's tools, the credentials, the deploy role's Amplify permissions simulated with the app's prefix, and the app and branch state (#1)
- **rollback:** the previous version recorded on the branch, or the one asked, is rebuilt from its git tag and published (#1)
- **plugin:** the AWS account is the apx-aws-lambda connect stack's (1.8.0 or later); the AWS Lambda connection is used when the AWS Amplify one is empty (#1)
