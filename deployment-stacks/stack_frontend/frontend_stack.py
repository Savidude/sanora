"""CDK stack for handling frontend resources."""

import os
from aws_cdk import (
    Stack,
    aws_iam as iam,
    aws_ssm as ssm,
    SecretValue,
)
from aws_cdk.aws_amplify_alpha import (
    App as AmplifyApp,
    CustomRule,
    GitHubSourceCodeProvider,
    Platform,
    RedirectStatus,
)

from constructs import Construct
from shared_resource_config import SharedValues, SSMParameterPaths


class FrontendStack(Stack):
    """CDK stack for handling frontend resources."""

    def __init__(
        self,
        scope: Construct,
        construct_id: str,
        shared_values: SharedValues,
        ssm_paths: SSMParameterPaths,
        **kwargs,
    ) -> None:
        super().__init__(scope, construct_id, **kwargs)

        amplify_role = iam.Role(
            self,
            shared_values.iam_amplify_service_role_name,
            assumed_by=iam.ServicePrincipal("amplify.amazonaws.com"),  # trust policy
        )

        allowed_params = [
            ssm_paths.cognito_user_pool_id,
            ssm_paths.cognito_user_pool_client_id,
            ssm_paths.apigw_messaging_service_url,
        ]
        amplify_ssm_policy = iam.Policy(
            self,
            "AmplifySSMReadPolicy",
            statements=[
                iam.PolicyStatement(
                    actions=["ssm:GetParameter"],
                    resources=[
                        ssm.StringParameter.from_string_parameter_name(
                            self, f"SSMParam{param.replace('/', '_')}", param
                        ).parameter_arn
                        for param in allowed_params
                    ]
                    + [
                        f"arn:aws:ssm:{self.region}:{self.account}:parameter/cdk-bootstrap/*"
                    ],
                )
            ],
        )
        amplify_role.attach_inline_policy(amplify_ssm_policy)

        amplify_role.add_managed_policy(
            iam.ManagedPolicy.from_aws_managed_policy_name(
                "AdministratorAccess-Amplify"
            )
        )
        amplify_role.add_managed_policy(
            iam.ManagedPolicy.from_aws_managed_policy_name(
                "service-role/AmplifyBackendDeployFullAccess"
            )
        )

        github_token = os.getenv("GITHUB_TOKEN")
        if not github_token:
            raise ValueError("GITHUB_TOKEN environment variable not set!")
        app = AmplifyApp(
            self,
            shared_values.amplify_sanora_frontend_app_name,
            role=amplify_role,
            platform=Platform.WEB,  # static hosting, not WEB_COMPUTE
            # No build_spec: Amplify reads amplify.yml from the repo.
            # Must match appRoot in amplify.yml.
            environment_variables={
                "AMPLIFY_MONOREPO_APP_ROOT": "web",
                # AL2023 build image provides Node 20+ (needed by Vite 7 / React 19).
                "_CUSTOM_IMAGE": "amplify:al2023",
                # Vite inlines these at build time. Public values, not secrets.
                # Changing them requires a new Amplify build.
                "VITE_COGNITO_USER_POOL_ID": ssm.StringParameter.value_for_string_parameter(
                    self, ssm_paths.cognito_user_pool_id
                ),
                "VITE_COGNITO_USER_POOL_CLIENT_ID": ssm.StringParameter.value_for_string_parameter(
                    self, ssm_paths.cognito_user_pool_client_id
                ),
                "VITE_API_BASE_URL": ssm.StringParameter.value_for_string_parameter(
                    self, ssm_paths.apigw_messaging_service_url
                ),
            },
            # SPA rewrite (status 200) so deep links return index.html.
            custom_rules=[
                CustomRule(
                    source=r"</^[^.]+$|\.(?!(css|gif|ico|jpg|js|png|txt|svg|woff|woff2|ttf|map|json|webp)$)([^.]+$)/>",
                    target="/index.html",
                    status=RedirectStatus.REWRITE,
                )
            ],
            source_code_provider=GitHubSourceCodeProvider(
                owner=shared_values.amplify_github_repo_owner,
                repository=shared_values.amplify_github_repo_name,
                oauth_token=SecretValue.unsafe_plain_text(github_token),
            ),
        )
        deploy_branch = app.add_branch(
            "main",
            auto_build=True,
            stage="PRODUCTION",
        )
        deploy_branch.add_environment("STAGE", "prod")
