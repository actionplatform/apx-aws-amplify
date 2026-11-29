"""The plugin: the aws/amplify deploy target, on the AWS account the connect stack connects."""

from __future__ import annotations

from collections.abc import Callable

from action_platform.abc import ConnectionCheck, Option, Options, Plugin
from apx_aws_lambda import connection
from apx_aws_lambda.plugin import CLOUDSHELL, connect_command


class AwsAmplifyPlugin(Plugin):
    slug = "aws-amplify"
    name = "AWS Amplify"
    description = "Deploy a static build to AWS Amplify Hosting, one branch per scope"
    min_core = "0.53.0"
    needs = [
        "tool: aws (bundled as a Python package when not on PATH), and what amplify.yml's commands run (node, npm)",
        "env: AWS_REGION; credentials from role_arn (the connected account's deploy role, OIDC, no keys) or the AWS CLI chain",
        "net: *.amazonaws.com, *.amplifyapp.com",
    ]
    options = [
        Option(
            "role_arn",
            "AWS account ID",
            "text",
            help="The account the connect stack connected; the same ID as AWS Lambda's. Paste the ID the command prints.",
            required=True,
            action_label="Connect AWS",
            action_url=CLOUDSHELL,
            action_copy=connect_command(),
        ),
    ]

    def check_connection(
        self, options: Options, identity: Callable[[str], str] | None = None
    ) -> ConnectionCheck:
        return connection.check(options, identity)
