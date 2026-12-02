import json
import unittest
from unittest.mock import patch

import aws_cdk as cdk
from aws_cdk import assertions
from aws_cdk import aws_s3_assets as s3_assets

from nomad_constructs.api_construct import FUNCTIONS_ROOT
from nomad_constructs.lambda_asset import PYTHON_CACHE_EXCLUDES, python_lambda_code
from stacks.nomad_stack import NomadStack


class ProjectApiConstructTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        app = cdk.App(context={"aws:cdk:bundling-stacks": []})
        stack = NomadStack(app, "ProjectApiTest")
        cls.template = assertions.Template.from_stack(stack)
        cls.resources = cls.template.to_json()["Resources"]

    def test_creation_is_authorized_and_all_registration_routes_are_preserved(self):
        projects_id = next(
            key for key, resource in self.resources.items()
            if resource["Type"] == "AWS::ApiGateway::Resource"
            and resource["Properties"]["PathPart"] == "projects"
            and "ParentId" in resource["Properties"]
            and "Fn::GetAtt" in resource["Properties"]["ParentId"]
        )
        by_id = next(
            key for key, resource in self.resources.items()
            if resource["Type"] == "AWS::ApiGateway::Resource"
            and resource["Properties"]["PathPart"] == "{projectId}"
            and resource["Properties"]["ParentId"] == {"Ref": projects_id}
        )
        submit_id = next(
            key for key, resource in self.resources.items()
            if resource["Type"] == "AWS::ApiGateway::Resource"
            and resource["Properties"]["PathPart"] == "submit"
            and resource["Properties"]["ParentId"] == {"Ref": by_id}
        )
        methods = {
            (resource["Properties"]["ResourceId"].get("Ref"), resource["Properties"]["HttpMethod"]): resource["Properties"]
            for resource in self.resources.values()
            if resource["Type"] == "AWS::ApiGateway::Method"
        }
        create = methods[(projects_id, "POST")]
        self.assertEqual("COGNITO_USER_POOLS", create["AuthorizationType"])
        self.assertIn("AuthorizerId", create)
        registration_uri = create["Integration"]["Uri"]
        for route in ((projects_id, "GET"), (by_id, "GET"), (by_id, "PATCH"), (submit_id, "POST")):
            self.assertEqual("NONE", methods[route]["AuthorizationType"])
            self.assertEqual(registration_uri, methods[route]["Integration"]["Uri"])
        self.assertEqual("AWS_PROXY", create["Integration"]["Type"])
        preflight = methods[(projects_id, "OPTIONS")]
        self.assertEqual("NONE", preflight["AuthorizationType"])
        headers = preflight["Integration"]["IntegrationResponses"][0]["ResponseParameters"]
        self.assertIn("Authorization", headers["method.response.header.Access-Control-Allow-Headers"])
        self.assertEqual("'http://localhost:3000'", headers["method.response.header.Access-Control-Allow-Origin"])

    def test_gateway_errors_have_cors_headers(self):
        for response_type in ("DEFAULT_4XX", "DEFAULT_5XX"):
            self.template.has_resource_properties("AWS::ApiGateway::GatewayResponse", {
                "ResponseType": response_type,
                "ResponseParameters": assertions.Match.object_like({
                    "gatewayresponse.header.Access-Control-Allow-Origin": "'http://localhost:3000'",
                    "gatewayresponse.header.Access-Control-Allow-Headers": "'Content-Type,Authorization'",
                }),
            })

    @patch("nomad_constructs.api_construct.DEFAULT_FRONTEND_ORIGIN", "http://localhost:3001")
    def test_centralized_frontend_origin_is_used_for_cors_and_registration_lambda(self):
        app = cdk.App(context={"aws:cdk:bundling-stacks": []})
        stack = NomadStack(app, "CustomFrontendOrigin")
        template = assertions.Template.from_stack(stack)
        resources = template.to_json()["Resources"]

        projects_id = next(
            key for key, resource in resources.items()
            if resource["Type"] == "AWS::ApiGateway::Resource"
            and resource["Properties"]["PathPart"] == "projects"
            and "Fn::GetAtt" in resource["Properties"].get("ParentId", {})
        )
        preflight = next(
            resource["Properties"] for resource in resources.values()
            if resource["Type"] == "AWS::ApiGateway::Method"
            and resource["Properties"]["ResourceId"] == {"Ref": projects_id}
            and resource["Properties"]["HttpMethod"] == "OPTIONS"
        )
        preflight_origin = preflight["Integration"]["IntegrationResponses"][0]["ResponseParameters"][
            "method.response.header.Access-Control-Allow-Origin"
        ]
        self.assertEqual("'http://localhost:3001'", preflight_origin)

        for response_type in ("DEFAULT_4XX", "DEFAULT_5XX"):
            template.has_resource_properties("AWS::ApiGateway::GatewayResponse", {
                "ResponseType": response_type,
                "ResponseParameters": assertions.Match.object_like({
                    "gatewayresponse.header.Access-Control-Allow-Origin": "'http://localhost:3001'",
                }),
            })

        registration = next(
            resource["Properties"] for key, resource in resources.items()
            if resource["Type"] == "AWS::Lambda::Function"
            and "ProjectRegistrationLambda" in key
        )
        self.assertEqual("http://localhost:3001", registration["Environment"]["Variables"]["FRONTEND_ORIGIN"])
        validation = next(
            resource["Properties"] for key, resource in resources.items()
            if resource["Type"] == "AWS::Lambda::Function"
            and "ProjectValidationLambda" in key
        )
        self.assertEqual("http://localhost:3001", validation["Environment"]["Variables"]["FRONTEND_ORIGIN"])

    def test_validation_keeps_its_logical_id_and_uses_both_private_subnets(self):
        validation = self.resources["ApiProjectValidationLambda9C68FA65"]["Properties"]
        self.assertEqual("main.handler", validation["Handler"])
        self.assertEqual("python3.12", validation["Runtime"])
        self.assertEqual(["arm64"], validation["Architectures"])
        self.assertEqual(15, validation["Timeout"])
        self.assertEqual(
            ["subnet-0855eb3b6313a0b17", "subnet-0b2ac62812d715782"],
            validation["VpcConfig"]["SubnetIds"],
        )
        self.assertEqual(1, len(validation["VpcConfig"]["SecurityGroupIds"]))
        variables = validation["Environment"]["Variables"]
        self.assertEqual({
            "ENVIRONMENT": "development",
            "DB_HOST": "db-nomad.cjee06yueexr.us-east-1.rds.amazonaws.com",
            "DB_PORT": "5432", "DB_NAME": "postgres",
            "DB_USER": "nomad_app",
            "FRONTEND_ORIGIN": "http://localhost:3000",
        }, variables)

    def test_validation_security_group_only_reaches_the_database(self):
        validation = self.resources["ApiProjectValidationLambda9C68FA65"]["Properties"]
        group_ref = validation["VpcConfig"]["SecurityGroupIds"][0]
        group_id = group_ref["Fn::GetAtt"][0]
        group = self.resources[group_id]["Properties"]
        rules = list(group.get("SecurityGroupEgress", [])) + [
            r["Properties"] for r in self.resources.values()
            if r["Type"] == "AWS::EC2::SecurityGroupEgress" and r["Properties"]["GroupId"] == group_ref
        ]
        self.assertEqual(1, len(rules))
        self.assertEqual({(5432, "sg-0b0e91786528e3f12")}, {(rule["FromPort"], str(rule["DestinationSecurityGroupId"])) for rule in rules})
        for rule in rules:
            self.assertEqual("tcp", rule["IpProtocol"])
            self.assertEqual(rule["FromPort"], rule["ToPort"])
            self.assertNotIn("CidrIp", rule)
            self.assertNotIn("CidrIpv6", rule)
        ingress = [
            r["Properties"] for r in self.resources.values()
            if r["Type"] == "AWS::EC2::SecurityGroupIngress"
            and r["Properties"]["GroupId"] == "sg-0b0e91786528e3f12"
        ]
        self.assertEqual(1, len(ingress))
        self.assertEqual(group_ref, ingress[0]["SourceSecurityGroupId"])
        self.assertEqual(5432, ingress[0]["FromPort"])
        self.assertEqual(5432, ingress[0]["ToPort"])
        self.assertNotIn("SecurityGroupIngress", group)

    def test_validation_role_has_vpc_access_and_may_only_connect_as_the_app_db_user(self):
        validation = self.resources["ApiProjectValidationLambda9C68FA65"]["Properties"]
        role_id = validation["Role"]["Fn::GetAtt"][0]
        role = self.resources[role_id]["Properties"]
        self.assertEqual(2, len(role["ManagedPolicyArns"]))
        for policy in ("AWSLambdaBasicExecutionRole", "AWSLambdaVPCAccessExecutionRole"):
            self.assertIn(f"service-role/{policy}", str(role["ManagedPolicyArns"]))
        statements = [
            statement for resource in self.resources.values()
            if resource["Type"] == "AWS::IAM::Policy"
            and {"Ref": role_id} in resource["Properties"].get("Roles", [])
            for statement in resource["Properties"]["PolicyDocument"]["Statement"]
        ]
        self.assertEqual(1, len(statements))
        statement = statements[0]
        self.assertEqual({"Effect": "Allow", "Action": "rds-db:connect"}, {k: statement[k] for k in ("Effect", "Action")})
        resource = json.dumps(statement["Resource"])
        self.assertIn(":rds-db:", resource)
        self.assertIn("dbuser:", resource)
        self.assertIn("DbiResourceId", resource)
        self.assertIn("/nomad_app", resource)
        self.assertNotIn("secretsmanager", json.dumps(self.resources))

    def test_validation_bundles_shared_modules_and_python_312_arm64_requirements(self):
        with patch("nomad_constructs.api_construct.python_lambda_code", wraps=python_lambda_code) as code:
            app = cdk.App(context={"aws:cdk:bundling-stacks": []})
            NomadStack(app, "BundledValidation")
        validation_call = next(call for call in code.call_args_list if call.args[0] == FUNCTIONS_ROOT / "validation")
        self.assertEqual({
            "requirements": ("psycopg[binary]>=3.2,<4", "typing_extensions>=4.6"),
            "shared": [FUNCTIONS_ROOT / "shared"],
        }, validation_call.kwargs)

    def test_other_lambda_assets_retain_their_original_hashes(self):
        app = cdk.App(context={"aws:cdk:bundling-stacks": []})
        stack = NomadStack(app, "UnchangedAssets")
        expected_assets = {
            logical_id: s3_assets.Asset(stack, f"ExpectedAsset{index}",
                path=str(FUNCTIONS_ROOT / directory),
                exclude=None if directory == "post_confirmation" else list(PYTHON_CACHE_EXCLUDES))
            for index, (logical_id, directory) in enumerate((
                ("AuthPostConfirmationLambda76B6DE9D", "post_confirmation"),
                ("AuthAdminUserProvisioningLambdaFD6FFD98", "admin_user_provisioning"),
                ("ApiProjectRegistrationLambda61D6B4DA", "registration"),
            ))
        }
        resources = assertions.Template.from_stack(stack).to_json()["Resources"]
        for logical_id, asset in expected_assets.items():
            self.assertEqual(asset.s3_object_key, resources[logical_id]["Properties"]["Code"]["S3Key"])

    def test_registration_lambda_has_only_basic_execution_permissions(self):
        registration = next(
            resource for key, resource in self.resources.items()
            if resource["Type"] == "AWS::Lambda::Function"
            and "ProjectRegistrationLambda" in key
        )["Properties"]
        role_id = registration["Role"]["Fn::GetAtt"][0]
        role = self.resources[role_id]["Properties"]
        self.assertNotIn("Policies", role)
        policies = role["ManagedPolicyArns"]
        self.assertEqual(1, len(policies))
        self.assertIn("service-role/AWSLambdaBasicExecutionRole", str(policies))
        for resource in self.resources.values():
            if resource["Type"] == "AWS::IAM::Policy":
                self.assertNotIn({"Ref": role_id}, resource["Properties"].get("Roles", []))
        self.assertNotIn("VpcConfig", registration)
        self.assertEqual(
            {"ENVIRONMENT": "development", "FRONTEND_ORIGIN": "http://localhost:3000"},
            registration["Environment"]["Variables"],
        )


if __name__ == "__main__":
    unittest.main()
