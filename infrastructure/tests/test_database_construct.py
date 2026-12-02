import json
import unittest
from pathlib import Path

import aws_cdk as cdk
from aws_cdk import assertions
from aws_cdk import aws_ec2 as ec2
from aws_cdk import aws_iam as iam
from aws_cdk import cloudformation_include as cfn_include

from nomad_constructs.database_construct import DatabaseConstruct
from stacks.nomad_stack import NomadStack


class DatabaseConstructTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        app = cdk.App(context={"aws:cdk:bundling-stacks": []})
        stack = NomadStack(app, "DatabaseTestStack")
        cls.database = stack.node.find_child("Database")
        cls.resources = assertions.Template.from_stack(stack).to_json()["Resources"]

    def test_imported_resources_keep_their_deployed_logical_ids_and_policies(self):
        expected = {
            "RDSDBInstance": "AWS::RDS::DBInstance",
            "EC2VPC": "AWS::EC2::VPC",
            "RDSDBSubnetGroupNomaddbsubnetgroup": "AWS::RDS::DBSubnetGroup",
            "EC2Subnet": "AWS::EC2::Subnet",
            "EC2SecurityGroup": "AWS::EC2::SecurityGroup",
            "EC2SubnetDJ": "AWS::EC2::Subnet",
        }
        for logical_id, resource_type in expected.items():
            with self.subTest(logical_id=logical_id):
                resource = self.resources[logical_id]
                self.assertEqual(resource_type, resource["Type"])
                self.assertEqual("Retain", resource["DeletionPolicy"])
                self.assertEqual("Retain", resource["UpdateReplacePolicy"])
        for resource_type in set(expected.values()):
            added = 1 if resource_type == "AWS::EC2::SecurityGroup" else 0
            self.assertEqual(
                list(expected.values()).count(resource_type) + added,
                sum(resource["Type"] == resource_type for resource in self.resources.values()),
            )

    def test_existing_database_settings_and_network_rules_are_preserved(self):
        database = self.resources["RDSDBInstance"]["Properties"]
        self.assertEqual("db-nomad", database["DBInstanceIdentifier"])
        self.assertEqual("postgres", database["Engine"])
        self.assertEqual(1, database["BackupRetentionPeriod"])
        self.assertTrue(database["DeletionProtection"])
        self.assertFalse(database["PubliclyAccessible"])
        self.assertEqual("nomad-db-subnet-group", database["DBSubnetGroupName"])
        self.assertEqual(["sg-0b0e91786528e3f12"], database["VPCSecurityGroups"])
        subnet_group = self.resources["RDSDBSubnetGroupNomaddbsubnetgroup"]["Properties"]
        self.assertEqual(
            ["subnet-0855eb3b6313a0b17", "subnet-0b2ac62812d715782"],
            subnet_group["SubnetIds"],
        )
        self.assertEqual("10.0.0.0/16", self.resources["EC2VPC"]["Properties"]["CidrBlock"])
        for logical_id, cidr in (("EC2Subnet", "10.0.1.0/24"), ("EC2SubnetDJ", "10.0.2.0/24")):
            subnet = self.resources[logical_id]["Properties"]
            self.assertEqual("vpc-0a87c06973c80eb39", subnet["VpcId"])
            self.assertEqual(cidr, subnet["CidrBlock"])
            self.assertFalse(subnet["MapPublicIpOnLaunch"])
        group = self.resources["EC2SecurityGroup"]["Properties"]
        self.assertEqual("vpc-0a87c06973c80eb39", group["VpcId"])
        self.assertEqual(
            [{"CidrIp": "155.246.151.34/32", "IpProtocol": "tcp", "FromPort": 5432, "ToPort": 5432}],
            group["SecurityGroupIngress"],
        )
        self.assertEqual(
            [{"CidrIp": "0.0.0.0/0", "IpProtocol": "-1"}],
            group["SecurityGroupEgress"],
        )

    def test_imported_resource_properties_are_byte_identical_to_the_template(self):
        app = cdk.App()
        stack = cdk.Stack(app, "OriginalDatabase")
        cfn_include.CfnInclude(
            stack, "Template",
            template_file=str(Path(__file__).parents[1] / "nomad_constructs" / "rds_template.yaml"),
            preserve_logical_ids=True,
        )
        original = assertions.Template.from_stack(stack).to_json()["Resources"]
        for logical_id, resource in original.items():
            with self.subTest(logical_id=logical_id):
                expected = dict(resource["Properties"])
                actual = dict(self.resources[logical_id]["Properties"])
                if logical_id == "RDSDBInstance":  # the one approved change
                    expected.pop("EnableIAMDatabaseAuthentication")
                    actual.pop("EnableIAMDatabaseAuthentication")
                self.assertEqual(
                    json.dumps(expected, sort_keys=True).encode(),
                    json.dumps(actual, sort_keys=True).encode(),
                )

    def test_access_imports_both_private_subnets_and_database_settings(self):
        access = self.database.access
        self.assertEqual("vpc-0a87c06973c80eb39", access.vpc.vpc_id)
        self.assertEqual(
            ["subnet-0855eb3b6313a0b17", "subnet-0b2ac62812d715782"],
            [subnet.subnet_id for subnet in access.subnets],
        )
        self.assertEqual(["us-east-1a", "us-east-1b"], [s.availability_zone for s in access.subnets])
        self.assertEqual("sg-0b0e91786528e3f12", access.db_sg.security_group_id)
        self.assertEqual("db-nomad.cjee06yueexr.us-east-1.rds.amazonaws.com", access.host)
        self.assertEqual(5432, access.port)
        self.assertEqual("postgres", access.name)
        self.assertEqual("nomad_app", access.user)

    def test_no_secrets_manager_or_vpc_endpoint_resources(self):
        types = {r["Type"] for r in self.resources.values()}
        self.assertNotIn("AWS::EC2::VPCEndpoint", types)
        self.assertFalse(any(t.startswith("AWS::SecretsManager::") for t in types))
        self.assertNotIn("secretsmanager", json.dumps(self.resources))

    def test_iam_authentication_is_the_only_changed_rds_property(self):
        app = cdk.App()
        stack = cdk.Stack(app, "OriginalDb")
        cfn_include.CfnInclude(
            stack, "Template",
            template_file=str(Path(__file__).parents[1] / "nomad_constructs" / "rds_template.yaml"),
            preserve_logical_ids=True,
        )
        original = dict(assertions.Template.from_stack(stack).to_json()["Resources"]["RDSDBInstance"]["Properties"])
        deployed = dict(self.resources["RDSDBInstance"]["Properties"])
        self.assertTrue(deployed.pop("EnableIAMDatabaseAuthentication"))
        original.pop("EnableIAMDatabaseAuthentication")
        self.assertEqual(original, deployed)

    def test_grant_connect_allows_only_the_app_user_on_this_instance(self):
        app = cdk.App()
        stack = cdk.Stack(app, "GrantTest", env=cdk.Environment(account="904233098281", region="us-east-1"))
        database = DatabaseConstruct(stack, "Database")
        role = iam.Role(stack, "Role", assumed_by=iam.ServicePrincipal("lambda.amazonaws.com"))
        database.access.grant_connect(role)
        template = assertions.Template.from_stack(stack)
        template.has_resource_properties("AWS::IAM::Policy", {"PolicyDocument": {"Statement": [{
            "Action": "rds-db:connect", "Effect": "Allow",
            "Resource": {"Fn::Join": ["", [
                "arn:", {"Ref": "AWS::Partition"}, ":rds-db:us-east-1:904233098281:dbuser:",
                {"Fn::GetAtt": ["RDSDBInstance", "DbiResourceId"]}, "/nomad_app",
            ]]},
        }], "Version": "2012-10-17"}})

    def test_allow_lambda_adds_one_separate_database_ingress_rule(self):
        app = cdk.App()
        stack = cdk.Stack(app, "AllowLambdaTest")
        database = DatabaseConstruct(stack, "Database")
        group = ec2.SecurityGroup(stack, "FunctionGroup", vpc=database.access.vpc, allow_all_outbound=False)
        database.access.allow_lambda(group)
        template = assertions.Template.from_stack(stack)
        template.resource_count_is("AWS::EC2::SecurityGroupIngress", 1)
        template.has_resource_properties("AWS::EC2::SecurityGroupIngress", {
            "GroupId": "sg-0b0e91786528e3f12",
            "IpProtocol": "tcp", "FromPort": 5432, "ToPort": 5432,
            "SourceSecurityGroupId": stack.resolve(group.security_group_id),
        })

    def test_migration_stack_uses_the_shared_network_constants(self):
        from nomad_constructs import network_ids
        from stacks import migration_stack

        for name in ("VPC_ID", "SUBNET_ID", "AVAILABILITY_ZONE", "DB_SECURITY_GROUP_ID", "DB_HOST", "DB_USER", "DB_NAME"):
            self.assertEqual(getattr(network_ids, name), getattr(migration_stack, name))


if __name__ == "__main__":
    unittest.main()
