"""CDK stack for managing resources for agent messaging functionality."""

from pathlib import Path

from aws_cdk import (
    CfnCondition,
    Fn,
    Stack,
    Duration,
    aws_cognito as cognito,
    aws_dynamodb as dynamodb,
    aws_ecr_assets as ecr_assets,
    aws_lambda as _lambda,
    aws_iam as iam,
    aws_apigateway as apigw,
    aws_cloudwatch as cloudwatch,
    aws_scheduler as scheduler,
    aws_secretsmanager as secretsmanager,
    aws_ssm as ssm,
    aws_s3 as s3,
    RemovalPolicy,
)
from constructs import Construct
from shared_resource_config import SharedValues, SSMParameterPaths

# Value of the /sanora/env SSM parameter for the dev environment.
DEV_ENVIRONMENT = "dev"
MESSAGING_TIMEOUT = Duration.seconds(100)
# Making one scene's audio takes 15-20 seconds: a performance script, then one
# Gemini TTS request (retried once), then MP3 encoding.
NARRATION_WORKER_TIMEOUT = Duration.seconds(150)
# Narration status and voices are kept for a week after their last write
# (sanora_contracts.NARRATION_RETENTION); audio asked for later is made again.
NARRATION_TABLE_TTL_ATTRIBUTE = "expires_at"
# One day longer than the narration items, so a link handed out just before an
# item expires still works.
NARRATION_AUDIO_RETENTION = Duration.days(8)


class AgentMessagingStack(Stack):
    """CDK stack for agent messaging resources."""

    def __init__(
        self,
        scope: Construct,
        construct_id: str,
        shared_values: SharedValues,
        ssm_paths: SSMParameterPaths,
        **kwargs,
    ) -> None:
        super().__init__(scope, construct_id, **kwargs)

        user_pool = self._create_cognito_resources(shared_values, ssm_paths)
        story_designer_table = self._create_story_designer_table(shared_values)
        tutor_session_table = self._create_tutor_session_table(shared_values)
        conversation_history_table = self._create_conversation_history_table(
            shared_values
        )
        learner_xp_table = self._create_learner_xp_table(shared_values)
        story_bucket = self._create_story_bucket(shared_values, ssm_paths)
        narration_bucket = self._create_narration_audio_bucket(
            shared_values, ssm_paths
        )
        narration_table = self._create_narration_table(shared_values)
        narration_worker = self._create_narration_worker_resources(
            shared_values, narration_table, narration_bucket
        )
        messaging_function = self._create_messaging_function_resources(
            shared_values,
            ssm_paths,
            story_designer_table,
            tutor_session_table,
            conversation_history_table,
            learner_xp_table,
            story_bucket,
            narration_table,
            narration_bucket,
            narration_worker,
        )
        story_designer_function = self._create_story_designer_function_resources(
            shared_values, ssm_paths, story_designer_table, story_bucket
        )
        self._create_story_designer_schedule(story_designer_function, ssm_paths)
        self._create_messaging_api_resources(
            user_pool, messaging_function, shared_values, ssm_paths
        )

    def _create_cognito_resources(
        self, shared_values: SharedValues, ssm_paths: SSMParameterPaths
    ) -> cognito.UserPool:
        """Create Cognito User Pool and User Pool Client for authentication."""

        user_pool = cognito.UserPool(
            self,
            shared_values.cognito_user_pool_name,
            self_sign_up_enabled=True,
            sign_in_aliases=cognito.SignInAliases(email=True, username=True),
            password_policy=cognito.PasswordPolicy(
                min_length=8,
                require_lowercase=True,
                require_uppercase=True,
                require_digits=True,
                require_symbols=False,
            ),
            account_recovery=cognito.AccountRecovery.EMAIL_ONLY,
        )
        # Store the User Pool ID in SSM Parameter Store
        ssm.StringParameter(
            self,
            "CognitoUserPoolIdParameter",
            parameter_name=ssm_paths.cognito_user_pool_id,
            string_value=user_pool.user_pool_id,
        )

        user_pool_client = user_pool.add_client(
            shared_values.congnito_user_pool_client_name,
            auth_flows=cognito.AuthFlow(user_password=True, user_srp=True),
            generate_secret=False,
            o_auth=cognito.OAuthSettings(
                flows=cognito.OAuthFlows(implicit_code_grant=True),
                callback_urls=[
                    # Add your Amplify/Frontend callback URLs here
                    "http://localhost:3000",
                ],
                logout_urls=[
                    "http://localhost:3000",
                ],
            ),
            supported_identity_providers=[
                cognito.UserPoolClientIdentityProvider.COGNITO
            ],
        )
        # Store the User Pool Client ID in SSM Parameter Store
        ssm.StringParameter(
            self,
            "CognitoUserPoolClientIdParameter",
            parameter_name=ssm_paths.cognito_user_pool_client_id,
            string_value=user_pool_client.user_pool_client_id,
        )

        return user_pool

    def _create_messaging_function_resources(
        self,
        shared_values: SharedValues,
        ssm_paths: SSMParameterPaths,
        story_designer_table: dynamodb.Table,
        tutor_session_table: dynamodb.Table,
        conversation_history_table: dynamodb.Table,
        learner_xp_table: dynamodb.Table,
        story_bucket: s3.Bucket,
        narration_table: dynamodb.Table,
        narration_bucket: s3.Bucket,
        narration_worker: _lambda.IFunction,
    ) -> _lambda.DockerImageFunction:
        """Create Lambda function for handling messaging."""

        tutor_agent_runtime_arn = ssm.StringParameter.value_for_string_parameter(
            self, ssm_paths.tutor_agent_runtime_arn
        )

        role = iam.Role(
            self,
            shared_values.iam_messaging_function_role_name,
            assumed_by=iam.ServicePrincipal("lambda.amazonaws.com"),
            role_name=shared_values.iam_messaging_function_role_name,
        )
        custom_policy_statements = [
            iam.PolicyStatement(
                actions=[
                    "logs:CreateLogGroup",
                    "logs:CreateLogStream",
                    "logs:PutLogEvents",
                ],
                resources=["*"],
            ),
            iam.PolicyStatement(
                actions=["bedrock-agentcore:InvokeAgentRuntime"],
                resources=[f"{tutor_agent_runtime_arn}*"],
            ),
        ]
        for statement in custom_policy_statements:
            role.add_to_policy(statement)

        gemini_secret = secretsmanager.Secret.from_secret_name_v2(
            self,
            "MessagingGeminiApiKeySecret",
            shared_values.secret_manager_gemini_api_key_name,
        )

        messaging_function = _lambda.DockerImageFunction(
            self,
            shared_values.lambda_messaging_function_name,
            function_name=shared_values.lambda_messaging_function_name,
            code=self._lambda_image_code("server"),
            role=role,
            memory_size=256,
            timeout=MESSAGING_TIMEOUT,
            architecture=_lambda.Architecture.X86_64,
            environment={
                "TUTOR_AGENT_RUNTIME_ARN": tutor_agent_runtime_arn,
                "STORY_DESIGNER_TABLE_NAME": story_designer_table.table_name,
                "TUTOR_SESSION_TABLE_NAME": tutor_session_table.table_name,
                "CONVERSATION_HISTORY_TABLE_NAME": (
                    conversation_history_table.table_name
                ),
                "LEARNER_XP_TABLE_NAME": learner_xp_table.table_name,
                "STORY_DESIGNER_BUCKET_NAME": story_bucket.bucket_name,
                "GEMINI_API_KEY_SECRET_NAME": gemini_secret.secret_name,
                "NARRATION_WORKER_FUNCTION_NAME": narration_worker.function_name,
                "NARRATION_TABLE_NAME": narration_table.table_name,
                "NARRATION_AUDIO_BUCKET_NAME": narration_bucket.bucket_name,
                # Set to "false" to stop making audio in the background; audio
                # is then made only when a learner presses play.
                "NARRATION_PREFETCH": "true",
            },
        )
        gemini_secret.grant_read(messaging_function)
        story_designer_table.grant_read_data(messaging_function)
        tutor_session_table.grant_read_write_data(messaging_function)
        conversation_history_table.grant_read_write_data(messaging_function)
        learner_xp_table.grant_read_write_data(messaging_function)
        story_bucket.grant_read(messaging_function)
        narration_table.grant_read_write_data(messaging_function)
        # Audio links are signed with the messaging function's credentials.
        narration_bucket.grant_read(messaging_function)
        narration_worker.grant_invoke(messaging_function)

        return messaging_function

    def _lambda_image_code(self, lambda_directory: str) -> _lambda.DockerImageCode:
        """The image built from `deployment-stacks/lambdas/<lambda_directory>/Dockerfile`.

        The build context is the repository root, so the image can install
        `packages/sanora-contracts`; everything the image does not use is left out.
        """
        repository_root = Path(__file__).parents[2]
        other_lambdas = [
            f"deployment-stacks/lambdas/{name}"
            for name in ("server", "narration_worker", "story_designer")
            if name != lambda_directory
        ]
        return _lambda.DockerImageCode.from_image_asset(
            str(repository_root),
            file=f"deployment-stacks/lambdas/{lambda_directory}/Dockerfile",
            # The functions run on x86_64; build for it on any machine (e.g. an arm64 Mac).
            platform=ecr_assets.Platform.LINUX_AMD64,
            exclude=[
                ".git",
                ".github",
                "agents",
                "examples",
                "deployment-stacks/stack_agents",
                "deployment-stacks/stack_agent_messaging",
                "deployment-stacks/stack_frontend",
                *other_lambdas,
                f"deployment-stacks/lambdas/{lambda_directory}/tests",
                "deployment-stacks/app.py",
                "deployment-stacks/cdk.json",
                "deployment-stacks/cdk.context.json",
                "deployment-stacks/requirements*.txt",
                "deployment-stacks/shared_resource_config.py",
                "**/.cdk.staging",
                "**/cdk.out",
            ],
        )

    def _create_narration_audio_bucket(
        self, shared_values: SharedValues, ssm_paths: SSMParameterPaths
    ) -> s3.Bucket:
        """Create the private bucket for scene narration audio.

        Learners download the audio through temporary links signed by the
        messaging function, so nothing in it is public.
        """
        deploy_env = ssm.StringParameter.value_for_string_parameter(self, ssm_paths.env)
        return s3.Bucket(
            self,
            shared_values.s3_narration_audio_bucket_name,
            bucket_name=f"{shared_values.s3_narration_audio_bucket_name}-{deploy_env}",
            block_public_access=s3.BlockPublicAccess.BLOCK_ALL,
            encryption=s3.BucketEncryption.S3_MANAGED,
            enforce_ssl=True,
            lifecycle_rules=[
                s3.LifecycleRule(
                    id="ExpireNarrationAudio",
                    expiration=NARRATION_AUDIO_RETENTION,
                )
            ],
            removal_policy=RemovalPolicy.DESTROY,
        )

    def _create_narration_table(self, shared_values: SharedValues) -> dynamodb.Table:
        """Create the table for each message's narration status and each session's voices.

        PK: ``USER#<cognito sub>#SESSION#<session id>``
        SK: ``NARRATION#<message id>`` or ``NARRATION_CAST``

        Everything in it can be made again, so it has no backups and is
        deleted with the stack. Items expire a week after their last write.
        """
        return dynamodb.Table(
            self,
            shared_values.dynamodb_narration_table_name,
            table_name=shared_values.dynamodb_narration_table_name,
            partition_key=dynamodb.Attribute(
                name="PK", type=dynamodb.AttributeType.STRING
            ),
            sort_key=dynamodb.Attribute(name="SK", type=dynamodb.AttributeType.STRING),
            billing_mode=dynamodb.BillingMode.PAY_PER_REQUEST,
            time_to_live_attribute=NARRATION_TABLE_TTL_ATTRIBUTE,
            removal_policy=RemovalPolicy.DESTROY,
        )

    def _create_narration_worker_resources(
        self,
        shared_values: SharedValues,
        narration_table: dynamodb.Table,
        narration_bucket: s3.Bucket,
    ) -> _lambda.DockerImageFunction:
        """Create the function that makes a Tutor message's audio in the background.

        The messaging function invokes it asynchronously after each new scene.
        It does not retry by itself: a failure is recorded, and the next time
        the learner asks for the audio it is started again (at most 3 attempts).
        """
        role = iam.Role(
            self,
            shared_values.iam_narration_worker_role_name,
            assumed_by=iam.ServicePrincipal("lambda.amazonaws.com"),
            role_name=shared_values.iam_narration_worker_role_name,
        )
        role.add_to_policy(
            iam.PolicyStatement(
                actions=[
                    "logs:CreateLogGroup",
                    "logs:CreateLogStream",
                    "logs:PutLogEvents",
                ],
                resources=["*"],
            )
        )

        gemini_secret = secretsmanager.Secret.from_secret_name_v2(
            self,
            "NarrationWorkerGeminiApiKeySecret",
            shared_values.secret_manager_gemini_api_key_name,
        )

        worker = _lambda.DockerImageFunction(
            self,
            shared_values.lambda_narration_worker_function_name,
            function_name=shared_values.lambda_narration_worker_function_name,
            code=self._lambda_image_code("narration_worker"),
            role=role,
            memory_size=512,
            timeout=NARRATION_WORKER_TIMEOUT,
            architecture=_lambda.Architecture.X86_64,
            retry_attempts=0,
            max_event_age=Duration.minutes(15),
            environment={
                "NARRATION_TABLE_NAME": narration_table.table_name,
                "NARRATION_AUDIO_BUCKET_NAME": narration_bucket.bucket_name,
                "GEMINI_API_KEY_SECRET_NAME": gemini_secret.secret_name,
            },
        )
        gemini_secret.grant_read(worker)
        # Only narration items: the worker never sees the conversations.
        narration_table.grant_read_write_data(worker)
        narration_bucket.grant_put(worker)

        cloudwatch.Alarm(
            self,
            "NarrationWorkerErrorsAlarm",
            metric=worker.metric_errors(period=Duration.hours(1)),
            threshold=5,
            evaluation_periods=1,
            comparison_operator=cloudwatch.ComparisonOperator.GREATER_THAN_OR_EQUAL_TO_THRESHOLD,
            treat_missing_data=cloudwatch.TreatMissingData.NOT_BREACHING,
            alarm_description="Scene narration failed 5 or more times in an hour",
        )
        return worker

    def _create_story_bucket(
        self, shared_values: SharedValues, ssm_paths: SSMParameterPaths
    ) -> s3.Bucket:
        """Create the bucket used to store generated story states."""
        # Resolved by CloudFormation at deploy time ("dev" / "stg" / "prd").
        deploy_env = ssm.StringParameter.value_for_string_parameter(self, ssm_paths.env)

        return s3.Bucket(
            self,
            shared_values.s3_stories_bucket_name,
            # S3 names are global across all AWS accounts; the account ID keeps the
            # name from colliding with a bucket someone else owns.
            bucket_name=(f"{shared_values.s3_stories_bucket_name}-{deploy_env}"),
            removal_policy=RemovalPolicy.DESTROY,
        )

    def _create_tutor_session_table(
        self, shared_values: SharedValues
    ) -> dynamodb.Table:
        """Create the authenticated Tutor session ownership registry."""
        return dynamodb.Table(
            self,
            shared_values.dynamodb_tutor_session_table_name,
            table_name=shared_values.dynamodb_tutor_session_table_name,
            partition_key=dynamodb.Attribute(
                name="PK", type=dynamodb.AttributeType.STRING
            ),
            sort_key=dynamodb.Attribute(name="SK", type=dynamodb.AttributeType.STRING),
            billing_mode=dynamodb.BillingMode.PAY_PER_REQUEST,
            time_to_live_attribute="expires_at",
            point_in_time_recovery_specification=dynamodb.PointInTimeRecoverySpecification(
                point_in_time_recovery_enabled=True
            ),
            removal_policy=RemovalPolicy.RETAIN,
        )

    def _create_conversation_history_table(
        self, shared_values: SharedValues
    ) -> dynamodb.Table:
        """Create the per-session Tutor conversation history table.

        PK: ``USER#<cognito sub>#SESSION#<session id>``
        SK: ``MSG#<ISO-8601 UTC timestamp>#<unique suffix>``
        """
        return dynamodb.Table(
            self,
            shared_values.dynamodb_conversation_history_table_name,
            table_name=shared_values.dynamodb_conversation_history_table_name,
            partition_key=dynamodb.Attribute(
                name="PK", type=dynamodb.AttributeType.STRING
            ),
            sort_key=dynamodb.Attribute(name="SK", type=dynamodb.AttributeType.STRING),
            billing_mode=dynamodb.BillingMode.PAY_PER_REQUEST,
            point_in_time_recovery_specification=dynamodb.PointInTimeRecoverySpecification(
                point_in_time_recovery_enabled=True
            ),
            removal_policy=RemovalPolicy.RETAIN,
        )

    def _create_learner_xp_table(self, shared_values: SharedValues) -> dynamodb.Table:
        """Create the table of XP awards and each learner's total.

        PK: ``USER#<cognito sub>``
        SK: ``TOTAL``, ``AWARD#<message id>`` or
        ``MESSAGE#<story id>#<hash of the message>``
        """
        return dynamodb.Table(
            self,
            shared_values.dynamodb_learner_xp_table_name,
            table_name=shared_values.dynamodb_learner_xp_table_name,
            partition_key=dynamodb.Attribute(
                name="PK", type=dynamodb.AttributeType.STRING
            ),
            sort_key=dynamodb.Attribute(name="SK", type=dynamodb.AttributeType.STRING),
            billing_mode=dynamodb.BillingMode.PAY_PER_REQUEST,
            point_in_time_recovery_specification=dynamodb.PointInTimeRecoverySpecification(
                point_in_time_recovery_enabled=True
            ),
            removal_policy=RemovalPolicy.RETAIN,
        )

    def _create_story_designer_table(
        self, shared_values: SharedValues
    ) -> dynamodb.Table:
        """Create the table used to store generated story responses."""

        table = dynamodb.Table(
            self,
            shared_values.dynamodb_story_table_name,
            table_name=shared_values.dynamodb_story_table_name,
            partition_key=dynamodb.Attribute(
                name="PK", type=dynamodb.AttributeType.STRING
            ),
            sort_key=dynamodb.Attribute(name="SK", type=dynamodb.AttributeType.STRING),
            billing_mode=dynamodb.BillingMode.PAY_PER_REQUEST,
            removal_policy=RemovalPolicy.RETAIN,
        )
        # Keep the existing GSI projections unchanged. DynamoDB does not allow
        # changing a GSI projection in place.
        table.add_global_secondary_index(
            index_name="DateIndex",
            partition_key=dynamodb.Attribute(
                name="date_index_pk", type=dynamodb.AttributeType.STRING
            ),
            sort_key=dynamodb.Attribute(
                name="date_index_sk", type=dynamodb.AttributeType.STRING
            ),
            projection_type=dynamodb.ProjectionType.INCLUDE,
            non_key_attributes=["id", "created_at", "s3_object_path"],
        )
        table.add_global_secondary_index(
            index_name="IdentifiedConceptIndex",
            partition_key=dynamodb.Attribute(
                name="concept_index_pk", type=dynamodb.AttributeType.STRING
            ),
            sort_key=dynamodb.Attribute(
                name="concept_index_sk", type=dynamodb.AttributeType.STRING
            ),
            projection_type=dynamodb.ProjectionType.INCLUDE,
            non_key_attributes=[
                "story_id",
                "grammar_concept_code",
                "identified",
                "total_findings",
                "created_at",
                "s3_object_path",
            ],
        )
        return table

    def _create_story_designer_function_resources(
        self,
        shared_values: SharedValues,
        ssm_paths: SSMParameterPaths,
        story_designer_table: dynamodb.Table,
        story_bucket: s3.Bucket,
    ) -> _lambda.DockerImageFunction:
        """Create a Lambda function for invoking the StoryDesigner runtime."""

        story_designer_runtime_arn = ssm.StringParameter.value_for_string_parameter(
            self, ssm_paths.story_designer_agent_runtime_arn
        )

        role = iam.Role(
            self,
            shared_values.iam_story_designer_function_role_name,
            assumed_by=iam.ServicePrincipal("lambda.amazonaws.com"),
            role_name=shared_values.iam_story_designer_function_role_name,
        )
        role.add_to_policy(
            iam.PolicyStatement(
                actions=[
                    "logs:CreateLogGroup",
                    "logs:CreateLogStream",
                    "logs:PutLogEvents",
                ],
                resources=["*"],
            )
        )
        role.add_to_policy(
            iam.PolicyStatement(
                actions=["bedrock-agentcore:InvokeAgentRuntime"],
                resources=[f"{story_designer_runtime_arn}*"],
            )
        )
        role.add_to_policy(
            iam.PolicyStatement(
                actions=["bedrock:InvokeModel"],
                resources=[
                    "arn:aws:bedrock:*::foundation-model/*",
                    f"arn:aws:bedrock:*:{self.account}:inference-profile/*",
                ],
            )
        )

        repository_root = Path(__file__).parents[2]
        story_designer_function = _lambda.DockerImageFunction(
            self,
            shared_values.lambda_story_designer_function_name,
            function_name=shared_values.lambda_story_designer_function_name,
            architecture=_lambda.Architecture.X86_64,
            code=_lambda.DockerImageCode.from_image_asset(
                str(repository_root),
                file="deployment-stacks/lambdas/story_designer/Dockerfile",
                exclude=[
                    "agents",
                    "deployment-stacks/stack_agents",
                    "deployment-stacks/stack_agent_messaging",
                    "deployment-stacks/stack_frontend",
                    "deployment-stacks/app.py",
                    "deployment-stacks/cdk.json",
                    "deployment-stacks/cdk.context.json",
                    "deployment-stacks/requirements*.txt",
                    "deployment-stacks/shared_resource_config.py",
                    "**/.cdk.staging",
                    "**/cdk.out",
                ],
                platform=ecr_assets.Platform.LINUX_AMD64,
            ),
            role=role,
            timeout=Duration.minutes(10),
            environment={
                "STORY_DESIGNER_RUNTIME_ARN": story_designer_runtime_arn,
                "STORY_DESIGNER_TABLE_NAME": story_designer_table.table_name,
                "STORY_DESIGNER_BUCKET_NAME": story_bucket.bucket_name,
            },
        )
        story_designer_table.grant_read_write_data(story_designer_function)
        story_bucket.grant_put(story_designer_function)
        return story_designer_function

    def _create_story_designer_schedule(
        self,
        story_designer_function: _lambda.IFunction,
        ssm_paths: SSMParameterPaths,
    ) -> None:
        """Invoke the StoryDesigner function daily at midnight Helsinki time.

        The schedule is disabled in the dev environment, so no stories are
        generated (and no model calls are paid for) there. It can still be
        enabled by hand in the EventBridge Scheduler console for a test, but
        the next deploy turns it off again.
        """

        # The environment name is only known to CloudFormation at deploy time,
        # so the choice is a CloudFormation condition rather than Python `if`.
        deploy_env = ssm.StringParameter.value_for_string_parameter(self, ssm_paths.env)
        is_dev = CfnCondition(
            self,
            "IsDevEnvironment",
            expression=Fn.condition_equals(deploy_env, DEV_ENVIRONMENT),
        )
        schedule_state = Fn.condition_if(
            is_dev.logical_id, "DISABLED", "ENABLED"
        ).to_string()

        scheduler_role = iam.Role(
            self,
            "StoryDesignerScheduleRole",
            assumed_by=iam.ServicePrincipal("scheduler.amazonaws.com"),
        )
        story_designer_function.grant_invoke(scheduler_role)

        scheduler.CfnSchedule(
            self,
            "StoryDesignerDailySchedule",
            description="Generate a new story every day at midnight Helsinki time",
            state=schedule_state,
            schedule_expression="cron(0 0 * * ? *)",
            schedule_expression_timezone="Europe/Helsinki",
            flexible_time_window=scheduler.CfnSchedule.FlexibleTimeWindowProperty(
                mode="OFF"
            ),
            target=scheduler.CfnSchedule.TargetProperty(
                arn=story_designer_function.function_arn,
                role_arn=scheduler_role.role_arn,
                input="{}",
                # A failed run could already have stored a story; don't retry
                # and risk duplicates. The alarm below surfaces failures.
                retry_policy=scheduler.CfnSchedule.RetryPolicyProperty(
                    maximum_retry_attempts=0
                ),
            ),
        )

        cloudwatch.Alarm(
            self,
            "StoryDesignerErrorsAlarm",
            metric=story_designer_function.metric_errors(period=Duration.hours(1)),
            threshold=1,
            evaluation_periods=1,
            comparison_operator=cloudwatch.ComparisonOperator.GREATER_THAN_OR_EQUAL_TO_THRESHOLD,
            treat_missing_data=cloudwatch.TreatMissingData.NOT_BREACHING,
            alarm_description="The daily StoryDesigner Lambda run failed",
        )

    def _create_messaging_api_resources(
        self,
        user_pool: cognito.UserPool,
        messaging_function: _lambda.DockerImageFunction,
        shared_values: SharedValues,
        ssm_paths: SSMParameterPaths,
    ) -> None:
        """Create API Gateway resources for messaging API."""

        # Role that API Gateway uses to push execution logs to CloudWatch Logs
        apigw_cw_role = iam.Role(
            self,
            "ApiGwCloudWatchRole",
            assumed_by=iam.ServicePrincipal("apigateway.amazonaws.com"),
            managed_policies=[
                iam.ManagedPolicy.from_aws_managed_policy_name(
                    "service-role/AmazonAPIGatewayPushToCloudWatchLogs"
                )
            ],
            description="Role for API Gateway to push execution logs to CloudWatch Logs",
        )
        # Set the account-level CloudWatch Logs role ARN for API Gateway
        cfn_account = apigw.CfnAccount(
            self, "ApiGatewayAccount", cloud_watch_role_arn=apigw_cw_role.role_arn
        )

        messaging_api = apigw.RestApi(
            self,
            shared_values.apigw_messaging_name,
            rest_api_name=shared_values.apigw_messaging_name,
            description="API Gateway fronting the Messaging Lambda.",
            # Integration timeouts above 29 seconds are only available to
            # Regional (and private) REST APIs, not edge-optimized ones.
            endpoint_configuration=apigw.EndpointConfiguration(
                types=[apigw.EndpointType.REGIONAL]
            ),
            default_cors_preflight_options=apigw.CorsOptions(
                allow_origins=apigw.Cors.ALL_ORIGINS,
                allow_methods=["GET", "POST", "OPTIONS"],
                allow_headers=apigw.Cors.DEFAULT_HEADERS,
            ),
            deploy_options=apigw.StageOptions(
                throttling_rate_limit=10,
                throttling_burst_limit=100,
                metrics_enabled=True,
                logging_level=apigw.MethodLoggingLevel.INFO,
                data_trace_enabled=False,
            ),
        )

        # Ensure the stage is only created after the account role is set,
        # avoiding the "CloudWatch Logs role ARN must be set" race condition.
        cfn_stage = messaging_api.deployment_stage.node.default_child
        cfn_stage.add_dependency(cfn_account)

        authorizer = apigw.CognitoUserPoolsAuthorizer(
            self,
            shared_values.apigw_messaging_authorizer_name,
            cognito_user_pools=[user_pool],
        )

        # Tutor turns run several LLM calls, so allow up to 100 seconds, matching
        # the messaging Lambda's timeout.
        messaging_integration = apigw.LambdaIntegration(
            messaging_function,
            proxy=True,
            timeout=MESSAGING_TIMEOUT,
        )

        api_res = messaging_api.root.add_resource("api")
        v1_res = api_res.add_resource("v1")

        daily_res = v1_res.add_resource("daily")
        chat_res = daily_res.add_resource("chat")
        initialize_res = chat_res.add_resource("initialize")
        initialize_res.add_method(
            "POST",
            messaging_integration,
            authorization_type=apigw.AuthorizationType.COGNITO,
            authorizer=authorizer,
        )

        continue_res = chat_res.add_resource("continue")
        continue_res.add_method(
            "POST",
            messaging_integration,
            authorization_type=apigw.AuthorizationType.COGNITO,
            authorizer=authorizer,
        )

        advance_res = chat_res.add_resource("advance")
        advance_res.add_method(
            "POST",
            messaging_integration,
            authorization_type=apigw.AuthorizationType.COGNITO,
            authorizer=authorizer,
        )

        clarify_res = chat_res.add_resource("clarify")
        clarify_res.add_method(
            "POST",
            messaging_integration,
            authorization_type=apigw.AuthorizationType.COGNITO,
            authorizer=authorizer,
        )

        read_aloud_res = chat_res.add_resource("read-aloud")
        read_aloud_res.add_method(
            "POST",
            messaging_integration,
            authorization_type=apigw.AuthorizationType.COGNITO,
            authorizer=authorizer,
        )

        history_res = chat_res.add_resource("history")
        history_res.add_method(
            "GET",
            messaging_integration,
            authorization_type=apigw.AuthorizationType.COGNITO,
            authorizer=authorizer,
        )

        audio_res = chat_res.add_resource("audio")
        audio_res.add_method(
            "GET",
            messaging_integration,
            authorization_type=apigw.AuthorizationType.COGNITO,
            authorizer=authorizer,
        )

        selection_res = daily_res.add_resource("select")
        calendar_res = selection_res.add_resource("calendar")
        month_res = calendar_res.add_resource("{month}")
        month_res.add_method(
            "GET",
            messaging_integration,
            authorization_type=apigw.AuthorizationType.COGNITO,
            authorizer=authorizer,
        )

        xp_res = v1_res.add_resource("xp")
        xp_res.add_method(
            "GET",
            messaging_integration,
            authorization_type=apigw.AuthorizationType.COGNITO,
            authorizer=authorizer,
        )

        # Store the API endpoint in SSM Parameter Store
        ssm.StringParameter(
            self,
            "MessagingApiEndpointParameter",
            parameter_name=ssm_paths.apigw_messaging_service_url,
            string_value=messaging_api.url,
        )
