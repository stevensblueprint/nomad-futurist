# Validation Lambda → PostgreSQL Implementation Plan (Issue #54)

> Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Replace the mock logic in `infrastructure/functions/validation/main.py` with
PostgreSQL reads and writes against `db-nomad`. Keep the existing routes, Cognito
group checks, and frontend field names.

**Revision 2 (IAM database authentication):** The first version of this plan stored the DB
password in Secrets Manager. That needs a VPC endpoint (about $7.70/month), because the VPC has
no NAT gateway. This version uses **IAM database authentication**. It costs $0, stores no
password, and needs no endpoint. The old plan is kept in
`2026-11-23-validation-lambda-postgres.secrets-manager-variant.md` as the fallback.

**Baseline:** the latest `origin/main`. When this plan was written that was `084d6ee`, which
includes the schema migrations from PR #48. Local `main` is behind and has uncommitted
changes (`flake.nix`, `flake.lock`, `.gitignore`, `.envrc`), so **do not work in the main
checkout**. Do all the work in the git worktree
`.worktrees/feat-issue-54-validation-postgres` (Task 0, done).

---

## Status

The first implementation (Secrets Manager variant) is written but **uncommitted** in the worktree. It passes all tests
(infrastructure 335, backend 320, frontend 93). Revision 2 changes part of it:

| Task | Status | Revision 2 impact |
| --- | --- | --- |
| 0 Worktree | Done | None |
| 1 Shared CDK | Done | **Rework (R1):** remove the secret and endpoint. Add IAM auth and `grant_connect`. |
| 2 `shared/db.py` | Done | **Rework (R2):** replace the secret fetch with an IAM token. |
| 3 Lambda wiring | Done | **Rework (R3):** replace the secret grant with `rds-db:connect`. Drop the 443 egress. |
| 3b DB role migration | New | **R4:** create the `nomad_app` user. |
| 4, 5, 6 Repository, handler, unit tests | Done | None |
| 7 Integration tests | Done | **R5:** run them as `nomad_app` to prove the grants. |
| 8 Dev seed | Done | None |
| 9 Frontend | Done | None |
| 10 Verify and deploy | Local part done | **R6:** new diff expectations and deploy steps. |

No task needs Secrets Manager access any more.

---

### Task 0: Create the worktree (done)

- [x] Worktree `.worktrees/feat-issue-54-validation-postgres` on branch `feat/issue-54-validation-postgres`, from `origin/main` (`084d6ee`).
- [ ] Before opening the PR, run `git fetch origin && git rebase origin/main`. Pick up #53's
  shared-infra changes the same way if they land first. Push with
  `git push -u origin feat/issue-54-validation-postgres`.
- [ ] After merge: `git worktree remove .worktrees/feat-issue-54-validation-postgres` from the main checkout,
  then `git branch -d feat/issue-54-validation-postgres`.

Dev environment: run commands from a subfolder of the worktree with `nix develop ../../..`
(the flake is in the main checkout). Infrastructure tests:
`cd infrastructure && nix develop ../../.. --command env PYTHONPATH=.. AWS_EC2_METADATA_DISABLED=true AWS_SHARED_CREDENTIALS_FILE=/dev/null AWS_CONFIG_FILE=/dev/null .venv/bin/python -m pytest tests`.

All paths in the tasks below are relative to the worktree root.

**Coordination:** Issue #53 (Registration Lambda → PostgreSQL, sofia-m12) needs the same
VPC, security group, DB user, packaging, and connection code. Tasks 1, 2 and 3b are the shared
parts. Land them first as a small PR, or agree with #53 on who owns them,
**before** either Lambda PR changes `api_construct.py`. #53 will need its own grants on
`nomad_app` (or its own DB user) in a later migration.

---

## Facts from the code that shape this plan

| Fact | Where | Consequence |
| --- | --- | --- |
| RDS is private (`PubliclyAccessible: false`). It runs in subnets `nomad-private-a` and `nomad-private-b`. The VPC has no NAT gateway and no VPC endpoints. | `nomad_constructs/rds_template.yaml` | A Lambda in the VPC can reach RDS but **not** AWS APIs such as Secrets Manager or SSM. Credentials must not need an AWS API call. |
| IAM auth tokens are signed **locally** by `boto3` (`generate_db_auth_token`). It makes no network call. | AWS docs | IAM database authentication works with no endpoint and no NAT. |
| The template has `EnableIAMDatabaseAuthentication: false`, and `ManageMasterUserPassword: false`. | `rds_template.yaml` | IAM auth must be switched on (Decision 1). Changing the property needs no interruption (AWS says no reboot; verify before deploy). |
| `CfnDBInstance` exposes `DbiResourceId` as an attribute. | CDK | CDK can build the `rds-db:connect` ARN with no manual lookup. |
| The RDS master user is `nomad`. The migrator Lambda connects as `nomad` with the password in its invoke payload. | `functions/db_migrator/handler.py` | The migrator can create the app DB user. The master password is used once and never stored. |
| VPC, subnet, SG, and host IDs are in `nomad_constructs/network_ids.py` (moved from `migration_stack.py`). | Task 1 (done) | Reuse them. Don't copy them. |
| `python_lambda_code()` supports pip requirements and shared modules (done). | `lambda_asset.py` | No change needed. |
| `NomadStack` creates `DatabaseConstruct` before `ApiConstruct` (done). | `stacks/nomad_stack.py` | No change needed. |
| `validation`: `verdict ∈ {approved, needs_revision, declined}`; `feedback`, `probing_questions`, `next_steps` are `NOT NULL`; `UNIQUE(project_id)`; `reviewer_id NOT NULL → users`; `updated_by → users`; there's an `updated_at` trigger. | `0008_validation.up.sql` | The field mapping and the 409/404 behavior follow directly from the schema. |
| The frontend sends `decision ∈ {approved, needs-changes, rejected}`, plus `feedback`, `questions`, `nextSteps`. | `ValidationForm.tsx` | Map `needs-changes↔needs_revision` and `rejected↔declined`. |
| `users.email` is `NOT NULL`, `cognito_sub` is `UNIQUE`. | `0002_users.up.sql` | Upsert reviewers from the `sub`, `email`, and `name` claims. Reject the request if the `email` claim is missing. |
| A disposable Postgres harness exists (`backend/scripts/test-db.sh`, `migrated_dsn` fixture). | `backend/tests/db/conftest.py` | Integration tests reuse it. |

---

## AWS checks (profile `bp2`, user `blau2`, account 904233098281)

- Confirmed: `nomad-private-a` is us-east-1a (10.0.1.0/24) and `nomad-private-b` is us-east-1b (10.0.2.0/24). The only subnets in the VPC are these two. `nomad-rds-sg` allows 5432 only from `155.246.151.34/32`. `NomadStack` is already deployed.
- Not verifiable with `blau2`: VPC endpoints, NAT gateways, and secrets (all denied). These no longer matter, because Revision 2 uses none of them.
- **Permissions that Revision 2 needs:** `cdk deploy` must be allowed to change the RDS instance (`rds:ModifyDBInstance`) through CloudFormation. Use the CDK bootstrap roles (`sts:AssumeRole` on `cdk-*-role-904233098281-us-east-1`). `blau2` does not need any Secrets Manager permission.

---

## Decisions (recommended defaults; confirm with the team)

1. **Credentials: IAM database authentication.**
   - **RDS setting (needs team approval):** change `EnableIAMDatabaseAuthentication` from `false` to `true` in `rds_template.yaml`. This is a one-property change. It needs no interruption. The deploy role makes it, so CloudFormation and the real setting stay in agreement. **The issue says not to edit the imported RDS instance, so ask the team first.** The CDK test must prove that this is the only changed property.
   - **Fallback if the team refuses the template change:** run `aws rds modify-db-instance --db-instance-identifier db-nomad --enable-iam-database-authentication --apply-immediately` once, and leave the template as it is. The template then disagrees with the real setting. Note this in the PR.
   - **DB user:** `nomad_app` with `LOGIN` and `GRANT rds_iam`, created by migration `0011` (Task 3b). It has least-privilege grants. The Lambda never uses the master user `nomad`.
   - **IAM policy:** the Lambda role gets `rds-db:connect` on `arn:aws:rds-db:us-east-1:904233098281:dbuser:<DbiResourceId>/nomad_app` only.
   - **Connection:** TLS with `sslmode=verify-full` and the bundled RDS certificate (already in place). The token is the password. It lasts 15 minutes and is used only when a connection opens.
   - Alternatives I'm not recommending: Secrets Manager or SSM (both need an interface VPC endpoint at about $7/month), and a password in a Lambda environment variable (not secure).
2. **Eligibility:** A project can be validated when `status IN ('pending','under_review')`. Projects with `approved` or `declined` status still appear in GET results when they already have a validation, so a reviewer can view and update it. `draft` and `archived` projects are never shown, and requests for them return 404.
3. **Project status side effects:** Out of scope. Saving a validation does **not** change `projects.status`. Note this in the PR; it's a likely follow-up.
4. **Partial PATCH:** PATCH accepts any non-empty subset of the four fields. POST requires all four. Unknown fields return 400. All values are trimmed strings and must be non-empty. Each field has a 10,000-character limit.
5. **Response shape:** Keep the current envelope and swap in the persisted values:
   - POST `201 {projectId, action: "created", validation: <ValidationDTO>}`
   - PATCH `200 {projectId, action: "updated", validation: <ValidationDTO>}`
   - `ValidationDTO = {validationId, decision, feedback, questions, nextSteps, reviewerId, updatedBy, createdAt, updatedAt}`, using frontend vocabulary and ISO timestamps.
   - GET list `200 {projects: [ProjectDTO]}`; GET one `200 {project: ProjectDTO}`
   - `ProjectDTO = {projectId, name, description, supportType, needs, fundingMin, fundingMax, status, submittedAt, hasValidation, validation: ValidationDTO|null}`
6. **Frontend:** Minimal change (done): `ValidationForm` fetches `GET /validation/projects/{id}` instead of using `mockProjects`, pre-fills the form, and picks POST or PATCH from `hasValidation`. `mock-projects.ts` is deleted.

---

## File structure (Revision 2 changes only)

- Modify `infrastructure/nomad_constructs/rds_template.yaml`: `EnableIAMDatabaseAuthentication: true` (Decision 1). No other property changes.
- Modify `infrastructure/nomad_constructs/database_construct.py`: remove the imported secret, the endpoint SG and the endpoint. `DatabaseAccess` gets `user`, `resource_id` and `grant_connect(role)`, and loses `secret` and `endpoint_sg`.
- Modify `infrastructure/functions/shared/db.py`: connect with an IAM token.
- Modify `infrastructure/nomad_constructs/api_construct.py`: `rds-db:connect` policy, `DB_USER` env var, no 443 egress, no `DB_SECRET_ARN`.
- Create `backend/migrations/versions/0011_app_role.up.sql` and `0011_app_role.down.sql`.
- Modify `backend/tests/db/test_validation_lambda_db.py`: run the Lambda as `nomad_app`.
- Modify tests: `test_database_construct.py`, `test_project_api_construct.py`, `test_validation_route.py`, `test_shared_db.py`, and the migration tests that count versions.
- Modify `backend/migrations/README.md`: document the role and IAM auth.
- Unchanged: `repository.py`, `main.py`, the frontend, `lambda_asset.py`, and the seed.

---

### Task 1 (R1): Shared DB access in CDK, IAM version

- [ ] In `rds_template.yaml`, change `EnableIAMDatabaseAuthentication: false` to `true`.
- [ ] In `DatabaseConstruct`, delete `AppDbSecret`, `SecretsManagerEndpointSecurityGroup` and `SecretsManagerEndpoint`. Remove the `aws_secretsmanager` import.
- [ ] `DatabaseAccess` fields: `vpc`, `subnets`, `db_sg`, `host`, `port`, `name`, `user`, `resource_id`. Set `user = "nomad_app"` (a constant in `network_ids.py`) and `resource_id = self.db.attr_dbi_resource_id`.
- [ ] Add the method:
  ```python
  def grant_connect(self, role: iam.IRole) -> None:
      role.add_to_principal_policy(iam.PolicyStatement(
          actions=["rds-db:connect"],
          resources=[Stack.of(role).format_arn(
              service="rds-db", resource="dbuser",
              resource_name=f"{self.resource_id}/{self.user}",
              arn_format=ArnFormat.COLON_RESOURCE_NAME,
          )],
      ))
  ```
  Check the generated ARN in a test. It must look like `arn:<partition>:rds-db:us-east-1:<account>:dbuser:<resource id>/nomad_app`.
- [ ] Keep `allow_lambda(fn_sg)` as it is. It emits a separate `AWS::EC2::SecurityGroupIngress` and does not modify `EC2SecurityGroup`.
- [ ] Test (`test_database_construct.py`): `RDSDBInstance` properties equal the template **except** `EnableIAMDatabaseAuthentication`, which is `true`. `EC2SecurityGroup` is byte-identical. There is exactly one `SecurityGroupIngress` on 5432 into `sg-0b0e91786528e3f12`. There is **no** `AWS::EC2::VPCEndpoint` and no `AWS::SecretsManager::*` resource and no `secretsmanager:` action in the synthesized template.

### Task 2 (R2): `functions/shared/db.py` with IAM tokens

- [ ] `get_connection()` reads `DB_HOST`, `DB_PORT`, `DB_NAME`, `DB_USER` and `AWS_REGION` (Lambda sets the last one itself). It creates a token on **every new connection**:
  ```python
  token = boto3.client("rds", region_name=region).generate_db_auth_token(
      DBHostname=host, Port=port, DBUsername=user, Region=region)
  psycopg.connect(host=host, port=port, dbname=name, user=user, password=token,
                  sslmode="verify-full", sslrootcert=str(CA_BUNDLE),
                  connect_timeout=5, options="-c statement_timeout=5000", autocommit=False)
  ```
  Never cache the token. A reconnect makes a fresh one. This removes `_secret` and the Secrets Manager call.
- [ ] Keep: one module-level connection per warm container, the closed/BAD check with one reconnect, `transaction()`, `DatabaseUnavailable`, the optional `boto3` import, and the `DATABASE_URL` test path (skip IAM and TLS).
- [ ] Tests (`test_shared_db.py`, mock `boto3`): the token is the `password` argument; the token is made once per connection and again after a reconnect; the token never appears in logs, exceptions or `repr`; a token or connect failure raises `DatabaseUnavailable("Database is unavailable.")`; the `DATABASE_URL` path never calls `boto3`.

### Task 3 (R3): Wire the Validation Lambda, IAM version

- [ ] `database.grant_connect(validation_lambda_role)` replaces `database.secret.grant_read(...)`.
- [ ] Environment: `DB_HOST`, `DB_PORT=5432`, `DB_NAME=postgres`, `DB_USER=nomad_app`, `FRONTEND_ORIGIN`. Remove `DB_SECRET_ARN`.
- [ ] Security group: egress to the DB SG on 5432 **only**. Remove the egress rule to the endpoint SG.
- [ ] Keep: VPC and private subnets, `allow_public_subnet=False`, `AWSLambdaVPCAccessExecutionRole` (explicit), the 15 second timeout, the construct IDs, and the unchanged Registration Lambda.
- [ ] CDK tests: the role has exactly one `rds-db:connect` statement on the expected ARN and no `secretsmanager:*` action; the Lambda SG has one egress rule (5432 to the DB SG); the env vars are as listed; all four routes still use the same Cognito authorizer; `test_registration_lambda_has_only_basic_execution_permissions` still passes.

### Task 3b (R4): `nomad_app` database user (new migration)

- [ ] `backend/migrations/versions/0011_app_role.up.sql`. Use `IF EXISTS` for `rds_iam`, because it exists on RDS only and the local test Postgres has no such role:
  ```sql
  DO $$
  BEGIN
      IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'nomad_app') THEN
          CREATE ROLE nomad_app LOGIN;
      END IF;
      IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'rds_iam') THEN
          GRANT rds_iam TO nomad_app;
      END IF;
  END
  $$;

  GRANT USAGE ON SCHEMA public TO nomad_app;
  GRANT SELECT, INSERT, UPDATE ON users      TO nomad_app;
  GRANT SELECT                 ON projects   TO nomad_app;
  GRANT SELECT, INSERT, UPDATE ON validation TO nomad_app;
  ```
  The role has no password. It can sign in only with an IAM token. It has no `DELETE`, no DDL, and no access to other tables.
- [ ] `0011_app_role.down.sql`: `REVOKE ALL ... FROM nomad_app;` on the three tables and the schema, then `DROP OWNED BY nomad_app; DROP ROLE IF EXISTS nomad_app;`.
- [ ] Follow the file and header conventions of `0010_nda_acceptances.*`. Update any migration test that counts versions or checks schema hashes (`test_runner.py`, `test_verify.py`, `test_section5.py`, `test_migration_stack.py`). Run the up, down and up cycle on the disposable Postgres.
- [ ] If the Lambda needs `FOR SHARE` on `projects` and Postgres demands more than `SELECT` for it, **do not widen the grant**. Replace `FOR SHARE` in `get_project_for_update` with a plain `SELECT`. The status check is then not locked, which is acceptable because Decision 3 means the Lambda never changes status. Record the change in the PR.
- [ ] Master-user note: the migrator connects as `nomad` (`rds_superuser`), which can create roles.

### Task 4: Repository layer (done, unchanged)

`functions/validation/repository.py` has `upsert_reviewer`, `list_projects`, `get_project`, `get_project_for_update`, `insert_validation` and `update_validation`. All SQL uses `%s` parameters.

### Task 5: Handler rewrite (done, unchanged)

`handler = make_handler(repository, get_connection)`. The 401 and 403 checks run before any DB work. Reviewer identity comes only from the claims.

### Task 6: Unit tests (done, unchanged)

`infrastructure/tests/test_validation_lambda.py` uses a fake repository.

### Task 7 (R5): Integration tests, run as `nomad_app`

- [ ] In the integration fixture, after the connection opens, run `SET ROLE nomad_app`. The Lambda code then runs with the real grants. Setup and truncate steps use the superuser connection.
- [ ] All existing Task 7 tests must still pass (list, GET, POST, 409, PATCH by a different reviewer, 404, decision round trip, rollback, persistence, reviewer upsert).
- [ ] New tests: as `nomad_app`, `DELETE FROM projects` and `DELETE FROM validation` fail with `permission denied`; `DROP TABLE` and `SELECT` on a table outside the grant list fail; inserting into `projects` fails.
- [ ] Document in `backend/migrations/README.md`: the `nomad_app` role, the IAM auth model, and how to run these tests.

### Task 8: Dev seed (done, unchanged)

`backend/seeds/dev_validation_seed.sql` and the migrator `seed` action. Needs no change. The seed runs as the master user `nomad`.

### Task 9: Frontend wiring (done, unchanged)

### Task 10 (R6): Verification and deployment

- [ ] Update the CDK CLI first. The npm `aws-cdk` (`^2.1142.0`) is too old for the CDK library (schema 55 needs CLI 2.1149.0 or later). Bump it in `infrastructure/package.json`, then `npm install`.
- [ ] Rebase on the latest remote (`git fetch origin && git rebase origin/main`), then run all three test suites: infrastructure, `cd backend && eval "$(scripts/test-db.sh start)" && uv run pytest` then `scripts/test-db.sh stop`, and `cd frontend && npm test && npm run lint && npx tsc --noEmit`.
- [ ] `npx cdk synth NomadStack`, then `npx cdk diff NomadStack`. The expected diff contains only these changes:
  - `+` Validation Lambda SG, SG ingress on `sg-0b0e…` (5432), IAM policy with `rds-db:connect`.
  - `~` `ProjectValidationLambda`: `VpcConfig`, env vars, timeout, code asset; `ValidationLambdaExecutionRole` managed policies.
  - `~` `RDSDBInstance`: **only** `EnableIAMDatabaseAuthentication` `false → true`, with no replacement and no interruption. (Not present if you took the CLI fallback.)
  - **No** other changes to `RDSDBInstance`, `EC2VPC`, `EC2Subnet*`, `EC2SecurityGroup`, the subnet group, Cognito, or the registration resources. **No** VPC endpoint and **no** secret. Paste the diff into the PR.
- [ ] Deployment steps for the PR description:
  1. Get team approval for Decision 1 (or use the CLI fallback).
  2. `npx cdk deploy NomadStack`. This enables IAM auth and creates the Lambda changes.
  3. Create the DB user: invoke the migrator with `{"action":"up", ...}`. Pass the master password from a mode-600 file, never on the command line or in the repo. This needs `-c deploy_migrator=true`. Then run `{"action":"seed","confirm":"dev-data", ...}`. Destroy the migrator stack afterwards.
  4. Smoke test with a dev TechnicalStaff token: `GET /validation/projects` → `POST` → `GET` (shows the validation) → `PATCH` → `GET` (shows `updatedBy`). A Founders token gets 403.
  5. If the Lambda returns 503, read its log group. The usual causes are: IAM auth not on yet, `nomad_app` missing or without `rds_iam`, or a wrong `DbiResourceId` in the policy.
- [ ] The PR body lists test output, the CDK diff, smoke-test requests and responses with tokens redacted, and the open follow-ups (project status transitions, grants for #53).

---

## Acceptance-criteria mapping

| Criterion | Evidence |
| --- | --- |
| Connects to the existing RDS over the private VPC | Task 3 CDK tests and the smoke test |
| Shared DB utilities are reused | Tasks 1, 2 and 3b (`DatabaseAccess`, `functions/shared/db.py`, `nomad_app`), shared with #53 |
| No stored password; least-privilege access | Task 2 (IAM token), Task 3b grants, Task 7 permission tests |
| Mocks removed | Task 5; grep shows no `MOCK_` |
| List and retrieve return persisted records | Task 7 list and GET tests |
| Insert, retrieve, and update work | Task 7 POST, GET, and PATCH tests |
| Reviewer association and attribution are preserved | Task 7 `reviewer_id` and `updated_by` tests |
| Duplicate returns 409; missing returns 404 | Tasks 6 and 7 |
| Only Admin, TechnicalStaff, and Mentors have access | Task 6 group matrix |
| Endpoints are preserved | `test_validation_route.py` passing |
| Field mapping is correct | Task 6 and Task 7 decision round trip |
| Atomic writes | Task 7 rollback test |
| CDK diff shows no unintended changes | Task 10 diff in the PR |
| End-to-end reviewer flow works | Task 10 smoke test (plus Task 9 for the UI) |

## Risks

- **RDS setting change:** The issue says not to edit the imported RDS instance. Get approval before deploy. The fallback is the one-time CLI command in Decision 1. AWS says enabling IAM auth needs no reboot. Verify this in the AWS docs before the deploy.
- **Permission to deploy:** `blau2` (or the deploy role) must be allowed to modify the RDS instance through CloudFormation. If not, an admin runs the deploy or the CLI fallback.
- **Wrong ARN or user name:** A wrong `DbiResourceId`, region or user name makes the connection fail with a generic 503. The CDK ARN test and the log group help to find it.
- **Role grants:** If `nomad_app` lacks a grant, a request fails at runtime. Task 7 runs the Lambda as `nomad_app` to catch this before deploy.
- **`rds_iam` and password login:** Once `rds_iam` is granted to a role, that role can sign in **only** with IAM tokens. This is the intended behavior.
- **Connection count:** `db.t4g.micro` has about 80 connections. One connection per warm container is fine at this scale. IAM auth allows up to 200 new connections per second. If concurrency grows, consider RDS Proxy (out of scope).
- **Conflicting #53 changes to `api_construct.py`, `nomad_stack.py` and the migrations:** Merge the shared parts first, or rebase onto whichever lands first. Migration numbers must not clash.
