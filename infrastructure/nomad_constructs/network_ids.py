"""IDs and connection settings for the existing Nomad network and database."""

VPC_ID = "vpc-0a87c06973c80eb39"
VPC_CIDR = "10.0.0.0/16"
SUBNET_ID = "subnet-0855eb3b6313a0b17"  # nomad-private-a; also used by the migrator
AVAILABILITY_ZONE = "us-east-1a"
PRIVATE_SUBNET_IDS = (SUBNET_ID, "subnet-0b2ac62812d715782")
PRIVATE_AVAILABILITY_ZONES = (AVAILABILITY_ZONE, "us-east-1b")
DB_SECURITY_GROUP_ID = "sg-0b0e91786528e3f12"
DB_HOST = "db-nomad.cjee06yueexr.us-east-1.rds.amazonaws.com"
DB_PORT = 5432
DB_USER = "nomad"
DB_NAME = "postgres"
APP_DB_USER = "nomad_app"  # IAM-authenticated, least-privilege user (migration 0011)
