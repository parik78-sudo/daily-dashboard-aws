#!/usr/bin/env python3
import os

import aws_cdk as cdk

from stacks.dashboard_stack import DashboardStack
from stacks.github_oidc_stack import GithubOidcStack

app = cdk.App()
env = cdk.Environment(
    account=os.getenv("CDK_DEFAULT_ACCOUNT"),
    region=os.getenv("CDK_DEFAULT_REGION") or app.node.try_get_context("region") or "ap-south-1",
)

DashboardStack(app, "DailyDashboard", env=env)

repo = app.node.try_get_context("githubRepo")
if repo and repo != "OWNER/REPO":
    GithubOidcStack(
        app, "DailyDashboardGithubOidc",
        repo=repo,
        existing_provider_arn=app.node.try_get_context("existingOidcProviderArn"),
        env=env,
    )

app.synth()
