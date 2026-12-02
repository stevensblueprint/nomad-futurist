import aws_cdk as cdk
from constructs import Construct

from nomad_constructs.migration_construct import MigrationConstruct
from nomad_constructs.network_ids import (
    AVAILABILITY_ZONE,
    DB_HOST,
    DB_NAME,
    DB_SECURITY_GROUP_ID,
    DB_USER,
    SUBNET_ID,
    VPC_ID,
)


class NomadMigrationStack(cdk.Stack):
    """One-off tooling that runs database migrations inside the VPC.

    The database password is sent in the invoke payload, not stored in the stack.
    Deploy only on purpose:  npx cdk deploy NomadMigrationStack -c deploy_migrator=true
    Remove with:             npx cdk destroy NomadMigrationStack -c deploy_migrator=true
    """

    def __init__(self, scope: Construct, construct_id: str, **kwargs) -> None:
        super().__init__(scope, construct_id, **kwargs)

        migration = MigrationConstruct(
            self,
            "Migration",
            vpc_id=VPC_ID,
            availability_zone=AVAILABILITY_ZONE,
            subnet_id=SUBNET_ID,
            db_security_group_id=DB_SECURITY_GROUP_ID,
            db_host=DB_HOST,
            db_user=DB_USER,
            db_name=DB_NAME,
        )
        cdk.CfnOutput(self, "MigratorFunctionName", value=migration.function.function_name)
