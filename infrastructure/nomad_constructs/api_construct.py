from __future__ import annotations

from pathlib import Path

import aws_cdk as cdk
from aws_cdk import (
    aws_apigateway as apigw,
    aws_cognito as cognito,
    aws_iam as iam,
    aws_ec2 as ec2,
    aws_secretsmanager as secretsmanager,
    aws_lambda as lambda_,
    aws_logs as logs,
)
from constructs import Construct
from nomad_constructs.lambda_asset import python_lambda_code
from nomad_constructs.registration_asset import registration_code


FUNCTIONS_ROOT = Path(__file__).resolve().parent.parent / "functions"
DEFAULT_FRONTEND_ORIGIN = "http://localhost:3000"


class ApiConstruct(Construct):
    def __init__(self, scope: Construct, construct_id: str, *, user_pool_id: str, admin_user_provisioning_lambda: lambda_.IFunction,) -> None:
        super().__init__(scope, construct_id)
        frontend_origin = DEFAULT_FRONTEND_ORIGIN
        
        registration_lambda_role = iam.Role(
            self,
            "RegistrationLambdaExecutionRole",
            assumed_by=iam.ServicePrincipal("lambda.amazonaws.com"),
        )
        registration_lambda_role.add_managed_policy(
            iam.ManagedPolicy.from_aws_managed_policy_name(
                "service-role/AWSLambdaBasicExecutionRole"  # Cloudwatch logs permissions
            )
        )

        validation_lambda_role = iam.Role(
            self,
            "ValidationLambdaExecutionRole",
            assumed_by=iam.ServicePrincipal("lambda.amazonaws.com"),
        )
        validation_lambda_role.add_managed_policy(
            iam.ManagedPolicy.from_aws_managed_policy_name(
                "service-role/AWSLambdaBasicExecutionRole"
            )
        )

        registration_log_group = logs.LogGroup(
            self,
            "ProjectRegistrationLambdaLogGroup",
            retention=logs.RetentionDays.ONE_WEEK,
            removal_policy=cdk.RemovalPolicy.DESTROY,
        )
        validation_log_group = logs.LogGroup(
            self,
            "ProjectValidationLambdaLogGroup",
            retention=logs.RetentionDays.ONE_WEEK,
            removal_policy=cdk.RemovalPolicy.DESTROY,
        )

        # Existing private subnet has no NAT; a private endpoint supplies Secrets Manager.
        vpc = ec2.Vpc.from_vpc_attributes(self, "RegistrationVpc",
            vpc_id="vpc-0a87c06973c80eb39", vpc_cidr_block="10.0.0.0/16", availability_zones=["us-east-1a"],
            private_subnet_ids=["subnet-0855eb3b6313a0b17"])
        subnet = ec2.Subnet.from_subnet_attributes(self, "RegistrationSubnet",
            subnet_id="subnet-0855eb3b6313a0b17", availability_zone="us-east-1a")
        lambda_sg = ec2.SecurityGroup(self, "RegistrationSecurityGroup", vpc=vpc,
            description="Registration Lambda", allow_all_outbound=False)
        db_sg = ec2.SecurityGroup.from_security_group_id(self, "RegistrationDbSecurityGroup", "sg-0b0e91786528e3f12")
        db_sg.connections.allow_from(lambda_sg, ec2.Port.tcp(5432), "Registration to PostgreSQL")
        endpoint_sg = ec2.SecurityGroup(self, "RegistrationSecretsEndpointSecurityGroup", vpc=vpc,
            description="Secrets Manager endpoint", allow_all_outbound=False)
        endpoint_sg.connections.allow_from(lambda_sg, ec2.Port.tcp(443), "Registration to Secrets Manager")
        ec2.InterfaceVpcEndpoint(self, "RegistrationSecretsEndpoint", vpc=vpc,
            service=ec2.InterfaceVpcEndpointAwsService.SECRETS_MANAGER,
            subnets=ec2.SubnetSelection(subnets=[subnet]), security_groups=[endpoint_sg], private_dns_enabled=True, open=False)
        secret_arn = cdk.CfnParameter(self, "RegistrationDbSecretArn", type="String", no_echo=True,
            description="ARN of an existing Secrets Manager secret with username and password")
        secret = secretsmanager.Secret.from_secret_complete_arn(self, "RegistrationDbSecret", secret_arn.value_as_string)
        secret.grant_read(registration_lambda_role)
        registration_lambda_role.add_managed_policy(iam.ManagedPolicy.from_aws_managed_policy_name(
            "service-role/AWSLambdaVPCAccessExecutionRole"))

        registration_lambda = lambda_.Function(
            self,
            "ProjectRegistrationLambda",
            runtime=lambda_.Runtime.PYTHON_3_12,
            handler="main.handler",
            code=registration_code(),
            vpc=vpc, vpc_subnets=ec2.SubnetSelection(subnets=[subnet]),
            security_groups=[lambda_sg],
            role=registration_lambda_role,
            memory_size=256,
            timeout=cdk.Duration.seconds(10),
            architecture=lambda_.Architecture.ARM_64,
            environment={
                "ENVIRONMENT": "development",
                "FRONTEND_ORIGIN": frontend_origin,
                "DB_HOST": "db-nomad.cjee06yueexr.us-east-1.rds.amazonaws.com",
                "DB_NAME": "postgres",
                "DB_SECRET_ARN": secret.secret_arn,
            },
            log_group=registration_log_group,
        )

        validation_lambda = lambda_.Function(
            self,
            "ProjectValidationLambda",
            runtime=lambda_.Runtime.PYTHON_3_12,
            handler="main.handler",
            code=python_lambda_code(FUNCTIONS_ROOT / "validation"),
            role=validation_lambda_role,
            memory_size=256,
            timeout=cdk.Duration.seconds(10),
            architecture=lambda_.Architecture.ARM_64,
            environment={
                "ENVIRONMENT": "development",
            },
            log_group=validation_log_group,
        )

        access_log_group = logs.LogGroup(
            self,
            "ProjectApiAccessLogs",
            retention=logs.RetentionDays.ONE_WEEK,
            removal_policy=cdk.RemovalPolicy.DESTROY,
        )


        api = apigw.RestApi(
            self,
            "ProjectApi",
            rest_api_name="nomad-project-api",
            description="Nomad Application API",
            deploy_options=apigw.StageOptions(
                stage_name="dev",
                tracing_enabled=True,
                logging_level=apigw.MethodLoggingLevel.INFO,
                data_trace_enabled=False,
                metrics_enabled=True,
                access_log_destination=apigw.LogGroupLogDestination(
                    access_log_group
                ),
                access_log_format=apigw.AccessLogFormat.json_with_standard_fields(
                    caller=True,
                    http_method=True,
                    ip=True,
                    protocol=True,
                    request_time=True,
                    resource_path=True,
                    response_length=True,
                    status=True,
                    user=True,
                ),
            ),
            default_cors_preflight_options=apigw.CorsOptions(
                allow_origins=[frontend_origin],
                allow_methods=[
                    "GET",
                    "POST",
                    "PATCH",
                    "OPTIONS",
                ],
                allow_headers=[
                    "Content-Type",
                    "Authorization",
                    "Idempotency-Key",
                ],
            ),
            cloud_watch_role=True,
        )

        user_pool = cognito.UserPool.from_user_pool_id(
            self, "ExistingUserPool", user_pool_id
        )
        authorizer = apigw.CognitoUserPoolsAuthorizer(
            self, "CognitoAuthorizer", cognito_user_pools=[user_pool],
        )

        # Errors rejected by API Gateway never reach the Lambda's CORS headers.
        for response_id, response_type in (
            ("DefaultClientError", apigw.ResponseType.DEFAULT_4_XX),
            ("DefaultServerError", apigw.ResponseType.DEFAULT_5_XX),
        ):
            api.add_gateway_response(
                response_id,
                type=response_type,
                response_headers={
                    "Access-Control-Allow-Origin": f"'{frontend_origin}'",
                    "Access-Control-Allow-Headers": "'Content-Type,Authorization,Idempotency-Key'",
                    "Access-Control-Allow-Methods": "'GET,POST,PATCH,OPTIONS'",
                },
            )

        registration_integration = apigw.LambdaIntegration(
            registration_lambda, proxy=True,
        )
        validation_integration = apigw.LambdaIntegration(
            validation_lambda, proxy=True,
        )
        admin_user_provisioning_integration = apigw.LambdaIntegration(
            admin_user_provisioning_lambda, proxy=True,
        )

        # Admin User Provisioning routes -> AdminUserProvisioningLambda
        admin = api.root.add_resource("admin")
        users = admin.add_resource("users")
        users.add_method("POST", admin_user_provisioning_integration, authorization_type=apigw.AuthorizationType.COGNITO, authorizer=authorizer,)

        # Project Registration routes -> ProjectRegistrationLambda
        projects = api.root.add_resource("projects")
        projects.add_method(
            "POST", registration_integration,
            authorization_type=apigw.AuthorizationType.COGNITO,
            authorizer=authorizer,
        )
        projects.add_method("GET", registration_integration, authorization_type=apigw.AuthorizationType.COGNITO, authorizer=authorizer)

        project_by_id = projects.add_resource("{projectId}")
        project_by_id.add_method("GET", registration_integration, authorization_type=apigw.AuthorizationType.COGNITO, authorizer=authorizer)
        project_by_id.add_method("PATCH", registration_integration, authorization_type=apigw.AuthorizationType.COGNITO, authorizer=authorizer)

        project_submit = project_by_id.add_resource("submit")
        project_submit.add_method("POST", registration_integration, authorization_type=apigw.AuthorizationType.COGNITO, authorizer=authorizer)

        # Project Validation routes -> ProjectValidationLambda
        validation = api.root.add_resource("validation")
        validation_projects = validation.add_resource("projects")
        validation_projects.add_method(
            "GET", validation_integration,
            authorization_type=apigw.AuthorizationType.COGNITO,
            authorizer=authorizer,
        )

        validation_project_by_id = validation_projects.add_resource("{projectId}")
        for method in ("GET", "PATCH", "POST"):
            validation_project_by_id.add_method(
                method, validation_integration,
                authorization_type=apigw.AuthorizationType.COGNITO,
                authorizer=authorizer,
            )


        cdk.CfnOutput(
            self,
            "ProjectApiUrl",
            value=api.url,
            description="Base URL for Nomad Application API",
        )
