"""Everything the dashboard needs: site, sign-in, API, data bucket, daily job, schedule, budget alert."""
import json
from pathlib import Path

from aws_cdk import (
    Aws,
    CfnOutput,
    Duration,
    RemovalPolicy,
    SecretValue,
    Stack,
    aws_apigatewayv2 as apigw,
    aws_apigatewayv2_authorizers as authorizers,
    aws_apigatewayv2_integrations as integrations,
    aws_budgets as budgets,
    aws_certificatemanager as acm,
    aws_cloudfront as cloudfront,
    aws_cloudfront_origins as origins,
    aws_cognito as cognito,
    aws_iam as iam,
    aws_lambda as lambda_,
    aws_logs as logs,
    aws_s3 as s3,
    aws_s3_deployment as s3deploy,
    aws_scheduler as scheduler,
    aws_secretsmanager as secretsmanager,
)
from constructs import Construct

ROOT = Path(__file__).resolve().parents[2]
PANELS = ["gmail", "stocks", "signals", "bda", "jobs"]


class DashboardStack(Stack):
    def __init__(self, scope: Construct, construct_id: str, **kwargs) -> None:
        super().__init__(scope, construct_id, **kwargs)
        ctx = self.node.try_get_context

        # ---------- Storage ----------
        site_bucket = s3.Bucket(
            self, "SiteBucket",
            block_public_access=s3.BlockPublicAccess.BLOCK_ALL,
            encryption=s3.BucketEncryption.S3_MANAGED,
            enforce_ssl=True,
            removal_policy=RemovalPolicy.DESTROY,
            auto_delete_objects=True,
        )
        data_bucket = s3.Bucket(
            self, "DataBucket",
            block_public_access=s3.BlockPublicAccess.BLOCK_ALL,
            encryption=s3.BucketEncryption.S3_MANAGED,
            enforce_ssl=True,
            versioned=True,  # lets you roll back holdings.json if something goes wrong
            lifecycle_rules=[s3.LifecycleRule(noncurrent_version_expiration=Duration.days(30))],
            removal_policy=RemovalPolicy.RETAIN,
        )

        # ---------- Secrets (fill in after first deploy; see README) ----------
        app_secret = secretsmanager.Secret(
            self, "AppSecret",
            description="Daily dashboard: Claude key and Gmail app password",
            secret_string_value=SecretValue.unsafe_plain_text(json.dumps({
                "ANTHROPIC_API_KEY": "REPLACE_ME",
                "GMAIL_ADDRESS": "REPLACE_ME",
                "GMAIL_APP_PASSWORD": "REPLACE_ME",
            })),
        )

        # ---------- Lambdas (stdlib + boto3 only, so no bundling step) ----------
        code = lambda_.Code.from_asset(str(ROOT / "backend"), exclude=["**/__pycache__", "**/*.pyc"])
        common_env = {"DATA_BUCKET": data_bucket.bucket_name}

        job_fn = lambda_.Function(
            self, "JobFunction",
            runtime=lambda_.Runtime.PYTHON_3_12,
            architecture=lambda_.Architecture.ARM_64,
            handler="job.handler.handler",
            code=code,
            timeout=Duration.minutes(10),
            memory_size=512,
            retry_attempts=0,  # a failed run shouldn't silently re-spend Claude tokens
            environment={
                **common_env,
                "SECRET_ARN": app_secret.secret_arn,
                "CLAUDE_MODEL": ctx("claudeModel") or "claude-sonnet-5-5",
                "MAIL_LOOKBACK_HOURS": "24",
                "MAIL_MAX_MESSAGES": "120",
                "MAX_POSITION_PCT": str(ctx("maxPositionPct") or 20),
                "BDA_URLS": ",".join(ctx("bdaUrls") or []),
                "JOB_PROFILE": ctx("jobProfile") or "",
                "JOB_LOOKBACK_HOURS": "48",
            },
            log_group=logs.LogGroup(self, "JobLogs", retention=logs.RetentionDays.ONE_MONTH, removal_policy=RemovalPolicy.DESTROY),
        )
        data_bucket.grant_read_write(job_fn)
        app_secret.grant_read(job_fn)

        api_fn = lambda_.Function(
            self, "ApiFunction",
            runtime=lambda_.Runtime.PYTHON_3_12,
            architecture=lambda_.Architecture.ARM_64,
            handler="api.handler.handler",
            code=code,
            timeout=Duration.seconds(15),
            memory_size=256,
            environment={
                **common_env,
                "JOB_FUNCTION_NAME": job_fn.function_name,
                "REFRESH_COOLDOWN_SECONDS": str(ctx("refreshCooldownSeconds") or 300),
                "DEFAULT_SYMBOL_SUFFIX": ctx("defaultSymbolSuffix") if ctx("defaultSymbolSuffix") is not None else ".NS",
            },
            log_group=logs.LogGroup(self, "ApiLogs", retention=logs.RetentionDays.ONE_MONTH, removal_policy=RemovalPolicy.DESTROY),
        )
        data_bucket.grant_read_write(api_fn)
        job_fn.grant_invoke(api_fn)

        # ---------- Sign-in (Cognito; only users you create can log in) ----------
        user_pool = cognito.UserPool(
            self, "UserPool",
            self_sign_up_enabled=False,
            sign_in_aliases=cognito.SignInAliases(email=True),
            mfa=cognito.Mfa.OPTIONAL,
            mfa_second_factor=cognito.MfaSecondFactor(otp=True, sms=False),
            account_recovery=cognito.AccountRecovery.EMAIL_ONLY,
            removal_policy=RemovalPolicy.RETAIN,
        )
        login_domain = user_pool.add_domain(
            "LoginDomain",
            cognito_domain=cognito.CognitoDomainOptions(
                domain_prefix=ctx("authDomainPrefix") or f"daily-dashboard-{Aws.ACCOUNT_ID}"
            ),
        )

        # ---------- API (HTTP API, JWT-checked) ----------
        http_api = apigw.HttpApi(self, "HttpApi", description="Daily dashboard API")
        api_origin_domain = f"{http_api.api_id}.execute-api.{Aws.REGION}.amazonaws.com"

        # ---------- CloudFront: site at /, API at /api/* (same origin, no CORS) ----------
        domain_name = ctx("domainName")
        cert_arn = ctx("certificateArn")  # must be an ACM cert in us-east-1
        api_cache_policy = cloudfront.CachePolicy(
            self, "ApiNoCache",
            default_ttl=Duration.seconds(0),
            min_ttl=Duration.seconds(0),
            max_ttl=Duration.seconds(1),
            header_behavior=cloudfront.CacheHeaderBehavior.allow_list("Authorization"),
            query_string_behavior=cloudfront.CacheQueryStringBehavior.all(),
        )
        distribution = cloudfront.Distribution(
            self, "Distribution",
            default_root_object="index.html",
            default_behavior=cloudfront.BehaviorOptions(
                origin=origins.S3BucketOrigin.with_origin_access_control(site_bucket),
                viewer_protocol_policy=cloudfront.ViewerProtocolPolicy.REDIRECT_TO_HTTPS,
                cache_policy=cloudfront.CachePolicy.CACHING_OPTIMIZED,
            ),
            additional_behaviors={
                "/api/*": cloudfront.BehaviorOptions(
                    origin=origins.HttpOrigin(api_origin_domain),
                    viewer_protocol_policy=cloudfront.ViewerProtocolPolicy.HTTPS_ONLY,
                    allowed_methods=cloudfront.AllowedMethods.ALLOW_ALL,
                    cache_policy=api_cache_policy,
                    origin_request_policy=cloudfront.OriginRequestPolicy.ALL_VIEWER_EXCEPT_HOST_HEADER,
                ),
            },
            domain_names=[domain_name] if domain_name and cert_arn else None,
            certificate=acm.Certificate.from_certificate_arn(self, "Cert", cert_arn) if domain_name and cert_arn else None,
            price_class=cloudfront.PriceClass.PRICE_CLASS_200,
        )

        site_urls = [f"https://{distribution.distribution_domain_name}/"]
        if domain_name and cert_arn:
            site_urls.append(f"https://{domain_name}/")

        client = user_pool.add_client(
            "WebClient",
            generate_secret=False,
            prevent_user_existence_errors=True,
            access_token_validity=Duration.hours(1),
            id_token_validity=Duration.hours(1),
            refresh_token_validity=Duration.days(7),
            o_auth=cognito.OAuthSettings(
                flows=cognito.OAuthFlows(authorization_code_grant=True),
                scopes=[cognito.OAuthScope.OPENID, cognito.OAuthScope.EMAIL, cognito.OAuthScope.PROFILE],
                callback_urls=site_urls,
                logout_urls=site_urls,
            ),
            supported_identity_providers=[cognito.UserPoolClientIdentityProvider.COGNITO],
        )

        authorizer = authorizers.HttpUserPoolAuthorizer("CognitoAuth", user_pool, user_pool_clients=[client])
        api_integration = integrations.HttpLambdaIntegration("ApiIntegration", api_fn)
        for method, path in [
            (apigw.HttpMethod.GET, "/api/summaries"),
            (apigw.HttpMethod.GET, "/api/holdings"),
            (apigw.HttpMethod.POST, "/api/holdings/upload"),
            (apigw.HttpMethod.POST, "/api/refresh"),
        ]:
            http_api.add_routes(path=path, methods=[method], integration=api_integration, authorizer=authorizer)

        # ---------- Frontend files + runtime config ----------
        s3deploy.BucketDeployment(
            self, "DeploySite",
            sources=[
                s3deploy.Source.asset(str(ROOT / "frontend")),
                s3deploy.Source.json_data("config.json", {
                    "loginDomain": login_domain.base_url(),
                    "clientId": client.user_pool_client_id,
                    "scheduleLabel": ctx("scheduleLabel") or "7:15 AM IST",
                }),
            ],
            destination_bucket=site_bucket,
            distribution=distribution,
            distribution_paths=["/*"],
        )

        # ---------- Daily schedule ----------
        scheduler_role = iam.Role(self, "SchedulerRole", assumed_by=iam.ServicePrincipal("scheduler.amazonaws.com"))
        job_fn.grant_invoke(scheduler_role)
        scheduler.CfnSchedule(
            self, "DailySchedule",
            description="Daily dashboard refresh",
            schedule_expression=ctx("scheduleCron") or "cron(15 7 * * ? *)",
            schedule_expression_timezone=ctx("scheduleTimezone") or "Asia/Kolkata",
            flexible_time_window=scheduler.CfnSchedule.FlexibleTimeWindowProperty(mode="OFF"),
            target=scheduler.CfnSchedule.TargetProperty(
                arn=job_fn.function_arn,
                role_arn=scheduler_role.role_arn,
                input=json.dumps({"panels": PANELS}),
                retry_policy=scheduler.CfnSchedule.RetryPolicyProperty(maximum_retry_attempts=0),
            ),
        )

        # ---------- Budget alert (optional) ----------
        alert_email = ctx("alertEmail")
        if alert_email:
            budgets.CfnBudget(
                self, "MonthlyBudget",
                budget=budgets.CfnBudget.BudgetDataProperty(
                    budget_type="COST",
                    time_unit="MONTHLY",
                    budget_limit=budgets.CfnBudget.SpendProperty(amount=float(ctx("budgetUsd") or 10), unit="USD"),
                ),
                notifications_with_subscribers=[
                    budgets.CfnBudget.NotificationWithSubscribersProperty(
                        notification=budgets.CfnBudget.NotificationProperty(
                            comparison_operator="GREATER_THAN", notification_type="ACTUAL", threshold=80,
                        ),
                        subscribers=[budgets.CfnBudget.SubscriberProperty(subscription_type="EMAIL", address=alert_email)],
                    )
                ],
            )

        CfnOutput(self, "SiteUrl", value=site_urls[-1])
        CfnOutput(self, "UserPoolId", value=user_pool.user_pool_id)
        CfnOutput(self, "AppSecretArn", value=app_secret.secret_arn)
        CfnOutput(self, "JobFunctionName", value=job_fn.function_name)
        CfnOutput(self, "DataBucketName", value=data_bucket.bucket_name)
