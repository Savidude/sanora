"""CDK stack for managing agent resources for agrent runtimes"""

from pathlib import Path

from aws_cdk import (
    CfnMapping,
    Stack,
    aws_bedrockagentcore as agentcore,
    aws_dynamodb as dynamodb,
    aws_ecr_assets as ecr_assets,
    aws_iam as iam,
    aws_secretsmanager as secretsmanager,
    aws_ssm as ssm,
    RemovalPolicy,
)
from constructs import Construct
from shared_resource_config import SharedValues, SSMParameterPaths


class AgentsStack(Stack):
    """CDK stack for managing agent resources for agent runtimes"""

    def __init__(
        self,
        scope: Construct,
        construct_id: str,
        shared_values: SharedValues,
        ssm_paths: SSMParameterPaths,
        **kwargs,
    ) -> None:
        super().__init__(scope, construct_id, **kwargs)

        story_designer_image = self._create_story_designer_image()
        tutor_agent_image = self._create_tutor_image()
        tutor_checkpoint_table = self._create_tutor_checkpoint_table(shared_values)

        # Secrets Manager secrets for agent API keys
        gemini_agent_key_secret = secretsmanager.Secret(
            self,
            shared_values.secret_manager_gemini_api_key_name,
            secret_name=shared_values.secret_manager_gemini_api_key_name,
            description="API key for the Gemini agent",
            removal_policy=RemovalPolicy.DESTROY,
        )

        # Created by hand before the deploy (see README). A secret created here would
        # start with a random value, and both agents would fail until it was replaced.
        anthropic_api_key_secret = secretsmanager.Secret.from_secret_name_v2(
            self,
            shared_values.secret_manager_anthropic_api_key_name,
            shared_values.secret_manager_anthropic_api_key_name,
        )

        # Holds the LangSmith API key used to trace the tutor; set its value
        # after deploy (see README).
        langsmith_api_key_secret = secretsmanager.Secret(
            self,
            shared_values.secret_manager_langsmith_api_key_name,
            secret_name=shared_values.secret_manager_langsmith_api_key_name,
            description="LangSmith API key for tracing the tutor agent",
            removal_policy=RemovalPolicy.DESTROY,
        )

        agent_execution_role, ecr_pull_policy = self._create_agent_execution_resources(
            shared_values=shared_values,
            gemini_secret=gemini_agent_key_secret,
            anthropic_secret=anthropic_api_key_secret,
            langsmith_secret=langsmith_api_key_secret,
            story_designer_image=story_designer_image,
            tutor_agent_image=tutor_agent_image,
        )
        tutor_checkpoint_table.grant_read_write_data(agent_execution_role)

        self._create_story_designer_runtime(
            image=story_designer_image,
            execution_role=agent_execution_role,
            gemini_secret=gemini_agent_key_secret,
            anthropic_secret=anthropic_api_key_secret,
            ecr_pull_policy=ecr_pull_policy,
            ssm_paths=ssm_paths,
            shared_values=shared_values,
        )
        self._create_tutor_runtime(
            image=tutor_agent_image,
            execution_role=agent_execution_role,
            gemini_secret=gemini_agent_key_secret,
            anthropic_secret=anthropic_api_key_secret,
            langsmith_secret=langsmith_api_key_secret,
            ecr_pull_policy=ecr_pull_policy,
            ssm_paths=ssm_paths,
            shared_values=shared_values,
            checkpoint_table=tutor_checkpoint_table,
        )

    def _create_story_designer_image(self) -> ecr_assets.DockerImageAsset:
        """Build the Story Designer container image."""
        return self._create_agent_image(
            construct_id="StoryDesignerImage",
            dockerfile="agents/Dockerfile",
        )

    def _create_tutor_image(self) -> ecr_assets.DockerImageAsset:
        """Build the Finnish tutor container image."""
        return self._create_agent_image(
            construct_id="TutorAgentImage",
            dockerfile="agents/Dockerfile.tutor",
        )

    def _create_agent_image(
        self, construct_id: str, dockerfile: str
    ) -> ecr_assets.DockerImageAsset:
        """Build an AgentCore container image from the repository root."""
        repository_root = Path(__file__).parents[2]
        return ecr_assets.DockerImageAsset(
            self,
            construct_id,
            directory=str(repository_root),
            file=dockerfile,
            exclude=[
                ".git",
                ".github",
                "deployment-stacks",
                "**/.venv",
                "**/__pycache__",
                "**/.pytest_cache",
                # Local `langgraph dev` state, rewritten while the server runs.
                "**/.langgraph_api",
                "**/.cdk.staging",
                "**/cdk.out",
            ],
            platform=ecr_assets.Platform.LINUX_ARM64,
        )

    def _create_tutor_checkpoint_table(
        self, shared_values: SharedValues
    ) -> dynamodb.Table:
        """Create the LangGraph checkpoint table used by the Tutor runtime."""
        return dynamodb.Table(
            self,
            shared_values.dynamodb_tutor_checkpoint_table_name,
            table_name=shared_values.dynamodb_tutor_checkpoint_table_name,
            partition_key=dynamodb.Attribute(
                name="PK", type=dynamodb.AttributeType.STRING
            ),
            sort_key=dynamodb.Attribute(
                name="SK", type=dynamodb.AttributeType.STRING
            ),
            billing_mode=dynamodb.BillingMode.PAY_PER_REQUEST,
            time_to_live_attribute="ttl",
            point_in_time_recovery_specification=dynamodb.PointInTimeRecoverySpecification(
                point_in_time_recovery_enabled=True
            ),
            removal_policy=RemovalPolicy.RETAIN,
        )

    def _create_agent_execution_resources(
        self,
        shared_values: SharedValues,
        gemini_secret: secretsmanager.Secret,
        anthropic_secret: secretsmanager.ISecret,
        langsmith_secret: secretsmanager.Secret,
        story_designer_image: ecr_assets.DockerImageAsset,
        tutor_agent_image: ecr_assets.DockerImageAsset,
    ) -> tuple[iam.Role, iam.Policy]:
        """Create the shared IAM resources used by both runtimes."""
        agent_execution_role = iam.Role(
            self,
            shared_values.iam_tutor_agent_execution_role_name,
            assumed_by=iam.ServicePrincipal("bedrock-agentcore.amazonaws.com"),
            role_name=shared_values.iam_tutor_agent_execution_role_name,
        )
        custom_policy_statements = [
            iam.PolicyStatement(
                actions=[
                    "bedrock:InvokeModel",
                    "bedrock:InvokeModelWithResponseStream",
                ],
                resources=[
                    "arn:aws:bedrock:*::foundation-model/*",
                    (f"arn:aws:bedrock:*:{self.account}:inference-profile/*"),
                ],
            ),
            iam.PolicyStatement(
                actions=[
                    "logs:DescribeLogStreams",
                    "logs:CreateLogGroup",
                    "logs:CreateLogStream",
                    "logs:PutLogEvents",
                    "logs:PutResourcePolicy",
                ],
                resources=[
                    f"arn:aws:logs:{self.region}:{self.account}:log-group:/aws/bedrock-agentcore/runtimes/*",
                ],
            ),
        ]
        for statement in custom_policy_statements:
            agent_execution_role.add_to_policy(statement)
        gemini_secret.grant_read(agent_execution_role)
        anthropic_secret.grant_read(agent_execution_role)
        langsmith_secret.grant_read(agent_execution_role)

        ecr_pull_policy = iam.Policy(
            self,
            "AgentCoreEcrPullPolicy",
            roles=[agent_execution_role],
            statements=[
                iam.PolicyStatement(
                    actions=["ecr:GetAuthorizationToken"],
                    resources=["*"],
                ),
                iam.PolicyStatement(
                    actions=[
                        "ecr:BatchGetImage",
                        "ecr:GetDownloadUrlForLayer",
                    ],
                    resources=[
                        story_designer_image.repository.repository_arn,
                        tutor_agent_image.repository.repository_arn,
                    ],
                ),
            ],
        )
        return agent_execution_role, ecr_pull_policy

    def _create_story_designer_runtime(
        self,
        image: ecr_assets.DockerImageAsset,
        execution_role: iam.Role,
        gemini_secret: secretsmanager.Secret,
        anthropic_secret: secretsmanager.ISecret,
        ecr_pull_policy: iam.Policy,
        ssm_paths: SSMParameterPaths,
        shared_values: SharedValues,
    ) -> agentcore.CfnRuntime:
        """Create and publish the Story Designer AgentCore runtime."""
        runtime = agentcore.CfnRuntime(
            self,
            shared_values.agentcore_story_designer_runtime_name,
            agent_runtime_name=shared_values.agentcore_story_designer_runtime_name,
            agent_runtime_artifact=agentcore.CfnRuntime.AgentRuntimeArtifactProperty(
                container_configuration=agentcore.CfnRuntime.ContainerConfigurationProperty(
                    container_uri=image.image_uri,
                )
            ),
            network_configuration=agentcore.CfnRuntime.NetworkConfigurationProperty(
                network_mode="PUBLIC",
            ),
            role_arn=execution_role.role_arn,
            environment_variables={
                "GEMINI_API_KEY_SECRET_ARN": gemini_secret.secret_arn,
                "ANTHROPIC_API_KEY_SECRET_ARN": anthropic_secret.secret_name,
                "WIND_DOWN_GRAMMAR_CONCEPT_THRESHOLD": "3",
                "WIND_DOWN_TURN_LIMIT": "3",
                "MAX_STORY_TURNS": "30",
                "MIN_STORY_TURNS": "15",
            },
            description="Sanora Finnish story designer AgentCore runtime",
        )
        ssm.StringParameter(
            self,
            "StoryDesignerRuntimeArnParameter",
            parameter_name=ssm_paths.story_designer_agent_runtime_arn,
            string_value=runtime.attr_agent_runtime_arn,
        )
        runtime.node.add_dependency(ecr_pull_policy)
        return runtime

    def _langsmith_environment(self, ssm_paths: SSMParameterPaths) -> str:
        """Return the LangSmith environment name for the deploy environment.

        The deploy environment ("dev" / "stg" / "prd") is an SSM value resolved
        by CloudFormation at deploy time, so it is mapped with a CfnMapping
        rather than a Python conditional.
        """
        deploy_env = ssm.StringParameter.value_for_string_parameter(
            self, ssm_paths.env
        )
        mapping = CfnMapping(
            self,
            "LangSmithEnvironments",
            mapping={
                "dev": {"name": "development"},
                "stg": {"name": "staging"},
                "prd": {"name": "production"},
            },
        )
        return mapping.find_in_map(deploy_env, "name")

    def _create_tutor_runtime(
        self,
        image: ecr_assets.DockerImageAsset,
        execution_role: iam.Role,
        gemini_secret: secretsmanager.Secret,
        anthropic_secret: secretsmanager.ISecret,
        langsmith_secret: secretsmanager.Secret,
        ecr_pull_policy: iam.Policy,
        ssm_paths: SSMParameterPaths,
        shared_values: SharedValues,
        checkpoint_table: dynamodb.Table,
    ) -> agentcore.CfnRuntime:
        """Create and publish the Finnish tutor AgentCore runtime."""
        runtime = agentcore.CfnRuntime(
            self,
            shared_values.agentcore_tutor_runtime_name,
            agent_runtime_name=shared_values.agentcore_tutor_runtime_name,
            agent_runtime_artifact=agentcore.CfnRuntime.AgentRuntimeArtifactProperty(
                container_configuration=agentcore.CfnRuntime.ContainerConfigurationProperty(
                    container_uri=image.image_uri,
                )
            ),
            network_configuration=agentcore.CfnRuntime.NetworkConfigurationProperty(
                network_mode="PUBLIC",
            ),
            role_arn=execution_role.role_arn,
            environment_variables={
                "GEMINI_API_KEY_SECRET_ARN": gemini_secret.secret_arn,
                "ANTHROPIC_API_KEY_SECRET_ARN": anthropic_secret.secret_name,
                "TUTOR_CHECKPOINT_TABLE_NAME": checkpoint_table.table_name,
                "LANGSMITH_API_KEY_SECRET_ARN": langsmith_secret.secret_arn,
                "LANGSMITH_TRACING": "true",
                "LANGSMITH_ENDPOINT": "https://eu.api.smith.langchain.com",
                "LANGSMITH_AGENT_ID": "sanora-tutor",
                "LANGSMITH_AGENT_ENVIRONMENT": self._langsmith_environment(ssm_paths),
            },
            description="Sanora Finnish tutor AgentCore runtime",
        )
        tutor_runtime_arn_parameter = ssm.StringParameter(
            self,
            "TutorRuntimeArnParameter",
            parameter_name=ssm_paths.tutor_agent_runtime_arn,
            string_value=runtime.attr_agent_runtime_arn,
        )
        # The deployed stack already owns this parameter name under the logical ID
        # of the old "AgentRuntimeArn" construct. Keep that ID so CloudFormation
        # updates the parameter in place instead of creating a duplicate first
        # (which fails with "already exists in stack").
        tutor_runtime_arn_parameter.node.default_child.override_logical_id(
            "AgentRuntimeArn3DFF5711"
        )
        runtime.node.add_dependency(ecr_pull_policy)
        return runtime
