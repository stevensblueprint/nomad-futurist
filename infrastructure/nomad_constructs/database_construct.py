from dataclasses import dataclass
from pathlib import Path

from aws_cdk import ArnFormat, Stack
from aws_cdk import aws_ec2 as ec2
from aws_cdk import aws_iam as iam
from aws_cdk import cloudformation_include as cfn_include
from constructs import Construct

from nomad_constructs.network_ids import (
    APP_DB_USER,
    DB_HOST,
    DB_NAME,
    DB_PORT,
    DB_SECURITY_GROUP_ID,
    PRIVATE_AVAILABILITY_ZONES,
    PRIVATE_SUBNET_IDS,
    VPC_CIDR,
    VPC_ID,
)


@dataclass(frozen=True)
class DatabaseAccess:
    """Private database access using IAM database authentication (no passwords)."""

    vpc: ec2.IVpc
    subnets: tuple[ec2.ISubnet, ...]
    db_sg: ec2.ISecurityGroup
    host: str
    port: int
    name: str
    user: str
    resource_id: str

    def allow_lambda(self, fn_sg: ec2.ISecurityGroup) -> None:
        """Add a separate ingress rule without changing the imported template."""
        self.db_sg.connections.allow_from(
            fn_sg, ec2.Port.tcp(self.port), "Application Lambda to PostgreSQL"
        )

    def grant_connect(self, role: iam.IRole) -> None:
        """Allow the role to sign in as the application database user only."""
        role.add_to_principal_policy(iam.PolicyStatement(
            actions=["rds-db:connect"],
            resources=[Stack.of(role).format_arn(
                service="rds-db", resource="dbuser",
                resource_name=f"{self.resource_id}/{self.user}",
                arn_format=ArnFormat.COLON_RESOURCE_NAME,
            )],
        ))


class DatabaseConstruct(Construct):
    """Preserve the database and network resources already imported into NomadStack."""

    def __init__(self, scope: Construct, construct_id: str) -> None:
        super().__init__(scope, construct_id)

        # These logical IDs and definitions match the deployed stack. Renaming
        # them would detach retained resources or create replacement resources.
        self.template = cfn_include.CfnInclude(
            self,
            "Template",
            template_file=str(Path(__file__).with_name("rds_template.yaml")),
            preserve_logical_ids=True,
        )
        self.db = self.template.get_resource("RDSDBInstance")

        vpc = ec2.Vpc.from_vpc_attributes(
            self, "Vpc",
            vpc_id=VPC_ID,
            vpc_cidr_block=VPC_CIDR,
            availability_zones=list(PRIVATE_AVAILABILITY_ZONES),
            private_subnet_ids=list(PRIVATE_SUBNET_IDS),
        )
        db_sg = ec2.SecurityGroup.from_security_group_id(
            self, "DbSecurityGroup", DB_SECURITY_GROUP_ID, mutable=True,
        )
        subnets = tuple(vpc.private_subnets)
        self.access = DatabaseAccess(
            vpc=vpc, subnets=subnets, db_sg=db_sg,
            host=DB_HOST, port=DB_PORT, name=DB_NAME,
            user=APP_DB_USER, resource_id=self.db.attr_dbi_resource_id,
        )
