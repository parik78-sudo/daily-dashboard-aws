"""One-time stack: lets GitHub Actions on your repo's main branch deploy, with no AWS keys stored in GitHub."""
from aws_cdk import CfnOutput, Duration, Stack, aws_iam as iam
from constructs import Construct


class GithubOidcStack(Stack):
    def __init__(self, scope: Construct, construct_id: str, *, repo: str, existing_provider_arn: str | None = None, **kwargs) -> None:
        super().__init__(scope, construct_id, **kwargs)

        if existing_provider_arn:
            provider_arn = existing_provider_arn
        else:
            provider = iam.OpenIdConnectProvider(
                self, "GitHubOidcProvider",
                url="https://token.actions.githubusercontent.com",
                client_ids=["sts.amazonaws.com"],
            )
            provider_arn = provider.open_id_connect_provider_arn

        role = iam.Role(
            self, "GitHubDeployRole",
            description=f"Deploys the daily dashboard from {repo} (main branch only)",
            max_session_duration=Duration.hours(1),
            assumed_by=iam.WebIdentityPrincipal(
                provider_arn,
                conditions={
                    "StringEquals": {"token.actions.githubusercontent.com:aud": "sts.amazonaws.com"},
                    "StringLike": {"token.actions.githubusercontent.com:sub": f"repo:{repo}:ref:refs/heads/main"},
                },
            ),
        )
        # CDK deploys by assuming the bootstrap roles it created (cdk bootstrap); nothing broader.
        role.add_to_policy(iam.PolicyStatement(
            actions=["sts:AssumeRole"],
            resources=[f"arn:aws:iam::{self.account}:role/cdk-*"],
        ))

        CfnOutput(self, "DeployRoleArn", value=role.role_arn)
