import json
from pathlib import Path
import unittest

import aws_cdk as cdk
from aws_cdk import assertions

from stacks.migration_stack import (
    DB_HOST,
    DB_NAME,
    DB_SECURITY_GROUP_ID,
    DB_USER,
    SUBNET_ID,
    NomadMigrationStack,
)

ENV = cdk.Environment(account="904233098281", region="us-east-1")


def synth() -> assertions.Template:
    # An empty list turns off local bundling (it needs network access and is slow).
    app = cdk.App(context={"aws:cdk:bundling-stacks": []})
    stack = NomadMigrationStack(app, "TestMigrationStack", env=ENV)
    return assertions.Template.from_stack(stack)


class MigrationStackTest(unittest.TestCase):
    def test_creates_only_the_expected_resource_types(self) -> None:
        template = synth()
        types = {r["Type"] for r in template.to_json()["Resources"].values()}
        self.assertEqual(
            {
                "AWS::Lambda::Function",
                "AWS::IAM::Role",
                "AWS::Logs::LogGroup",
                "AWS::EC2::SecurityGroup",
                "AWS::EC2::SecurityGroupIngress",
                "AWS::EC2::SecurityGroupEgress",
            },
            types,
        )
        self.assertNotIn("AWS::RDS::DBInstance", types)
        self.assertNotIn("AWS::EC2::VPC", types)
        self.assertNotIn("AWS::EC2::VPCEndpoint", types)
        self.assertNotIn("AWS::IAM::Policy", types)

    def test_no_secrets_manager_anywhere(self) -> None:
        template = synth()
        self.assertNotIn("secretsmanager", json.dumps(template.to_json()))

    def test_lambda_runs_in_the_private_subnet(self) -> None:
        template = synth()
        template.resource_count_is("AWS::Lambda::Function", 1)
        template.has_resource_properties(
            "AWS::Lambda::Function",
            {
                "FunctionName": "nomad-db-migrator",
                "Runtime": "python3.12",
                "Handler": "handler.handler",
                "Architectures": ["arm64"],
                "Timeout": 300,
                "Environment": {
                    "Variables": {
                        "DB_HOST": DB_HOST,
                        "DB_USER": DB_USER,
                        "DB_NAME": DB_NAME,
                        "DB_PORT": "5432",
                    }
                },
                "VpcConfig": {
                    "SubnetIds": [SUBNET_ID],
                    "SecurityGroupIds": [assertions.Match.any_value()],
                },
            },
        )

    def test_environment_has_no_password_like_names(self) -> None:
        template = synth()
        functions = template.find_resources("AWS::Lambda::Function")
        self.assertEqual(1, len(functions))
        props = next(iter(functions.values()))["Properties"]
        variables = props["Environment"]["Variables"]
        for name in variables:
            lowered = name.lower()
            self.assertNotIn("password", lowered)
            self.assertNotIn("secret", lowered)

    def test_database_security_group_allows_only_the_migrator_group(self) -> None:
        template = synth()
        template.resource_count_is("AWS::EC2::SecurityGroupIngress", 1)
        template.has_resource_properties(
            "AWS::EC2::SecurityGroupIngress",
            {
                "GroupId": DB_SECURITY_GROUP_ID,
                "IpProtocol": "tcp",
                "FromPort": 5432,
                "ToPort": 5432,
                "SourceSecurityGroupId": assertions.Match.any_value(),
            },
        )
        ingress = template.find_resources("AWS::EC2::SecurityGroupIngress")
        for rule in ingress.values():
            self.assertNotIn("CidrIp", rule["Properties"])

    def test_exactly_one_security_group(self) -> None:
        template = synth()
        template.resource_count_is("AWS::EC2::SecurityGroup", 1)

    def test_migrator_egress_only_to_database_on_5432(self) -> None:
        template = synth()
        template.resource_count_is("AWS::EC2::SecurityGroupEgress", 1)
        template.has_resource_properties(
            "AWS::EC2::SecurityGroupEgress",
            {
                "DestinationSecurityGroupId": DB_SECURITY_GROUP_ID,
                "IpProtocol": "tcp",
                "FromPort": 5432,
                "ToPort": 5432,
            },
        )
        egress = template.find_resources("AWS::EC2::SecurityGroupEgress")
        for rule in egress.values():
            self.assertNotIn("CidrIp", rule["Properties"])


class BundleRequirementsTest(unittest.TestCase):
    def test_typing_extensions_is_bundled_for_python_312(self) -> None:
        # psycopg imports typing_extensions on Python 3.12. Pip decides this on the
        # build machine, which can run a newer Python, so the package is listed.
        from nomad_constructs.migration_construct import PIP_REQUIREMENTS

        self.assertTrue(any(r.startswith("typing_extensions") for r in PIP_REQUIREMENTS))

    def test_report_py_is_in_source_files(self) -> None:
        from nomad_constructs.migration_construct import _source_files

        names = {p.name for p in _source_files()}
        self.assertIn("report.py", names)

    def test_section5_is_in_integrity_test_files(self) -> None:
        from nomad_constructs.migration_construct import INTEGRITY_TEST_FILES, _source_files

        self.assertIn("test_section5.py", INTEGRITY_TEST_FILES)
        names = {p.name for p in _source_files()}
        self.assertIn("test_section5.py", names)


def test_seed_file_is_in_migrator_source_hash(monkeypatch):
    from nomad_constructs import migration_construct as migration

    seed = migration.REPO_ROOT / "backend/seeds/dev_validation_seed.sql"
    assert seed in migration._source_files()
    before = migration.source_hash()
    assert migration.source_hash() == before
    read_bytes = Path.read_bytes
    monkeypatch.setattr(
        Path, "read_bytes",
        lambda path: read_bytes(path) + (b"\n-- changed seed" if path == seed else b""),
    )
    assert migration.source_hash() != before


def test_local_migrator_bundle_contains_seed(tmp_path, monkeypatch):
    from nomad_constructs import migration_construct as migration

    monkeypatch.setattr(migration.subprocess, "run", lambda *args, **kwargs: None)
    assert migration._LocalBundling().try_bundle(str(tmp_path), None)
    assert (tmp_path / "seeds/dev_validation_seed.sql").read_bytes() == (
        migration.REPO_ROOT / "backend/seeds/dev_validation_seed.sql"
    ).read_bytes()
