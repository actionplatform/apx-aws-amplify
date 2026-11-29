## v1.0.0 — 2026-11-29

### Features
- **target:** `aws/amplify` deploys a release tag to AWS Amplify Hosting: one app per platform app, tagged with its `action-platform:prefix`, one branch per scope. The overlay's `amplify.yml` builds on the platform, its artifacts are published as a manual deployment, the job is followed to `SUCCEED` and the branch's url has to answer (#1)
- **readiness:** the overlay at the tag, a static-site check that refuses Node server apps, the build's tools, the credentials, the deploy role's Amplify permissions simulated with the app's prefix, and the app and branch state (#1)
- **rollback:** the previous version recorded on the branch, or the one asked, is rebuilt from its git tag and published (#1)
- **plugin:** the AWS account is the apx-aws-lambda connect stack's (1.8.0 or later); the AWS Lambda connection is used when the AWS Amplify one is empty (#1)
