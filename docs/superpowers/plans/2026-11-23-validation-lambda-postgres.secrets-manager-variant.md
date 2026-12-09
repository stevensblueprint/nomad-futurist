# Validation Lambda → PostgreSQL Implementation Plan (Issue #54)

> Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Replace the mock logic in `infrastructure/functions/validation/main.py` with
PostgreSQL reads and writes against `db-nomad`. Keep the existing routes, Cognito
group checks, and frontend field names.

**Baseline:** the latest `origin/main`. When this plan was written that was `084d6ee`, which
includes the schema migrations from PR #48. Local `main` is behind and has uncommitted
changes (`flake.nix`, `flake.lock`, `.gitignore`, `.envrc`), so **do not work in the main
checkout**. Do all the work in a separate git worktree (Task 0).

---

### Task 0: Create the worktree from the latest remote branch

- [ ] Fetch, then create the worktree and branch from the remote tip (not from local `main`):
  ```bash
  cd /home/blau/Stevens/Blueprint/nomad-futurist
  git fetch origin --prune
  git worktree add --no-track -b feat/issue-54-validation-postgres \
    .worktrees/feat-issue-54-validation-postgres origin/main
  cd .worktrees/feat-issue-54-validation-postgres
  git log -1 --oneline                        # confirm it matches `git rev-parse origin/main`
  ```
  The branch already exists if you're re-running this. In that case use
  `git worktree add .worktrees/feat-issue-54-validation-postgres feat/issue-54-validation-postgres`, then
  `git rebase origin/main` inside the worktree.
- [ ] Copy this plan into the worktree. It's untracked in the main checkout, so the worktree won't have it:
  `cp ../../docs/superpowers/plans/2026-11-23-validation-lambda-postgres.md docs/superpowers/plans/`.
- [ ] Dev environment. Your `flake.nix` and `.envrc` changes are uncommitted in the main
  checkout, so the worktree doesn't have them. Use the main checkout's shell with
  `nix develop ../..`, or copy `.envrc` in and run `direnv allow`. Then install the
  dependencies inside the worktree: `cd infrastructure && pip install -r requirements.txt`
  (or use the venv from the flake), `cd backend && uv sync`, and
  `cd infrastructure && npm ci` (CDK CLI). Run `cd frontend && npm ci` only if you do Task 9.
- [ ] Baseline check before changing anything: `cd infrastructure && python -m pytest tests`.
  All tests should pass on the untouched remote tip.
- [ ] Before opening the PR, run `git fetch origin && git rebase origin/main`. Pick up #53's
  shared-infra changes the same way if they land first. Push with
  `git push -u origin feat/issue-54-validation-postgres`.
- [ ] After merge: `git worktree remove .worktrees/feat-issue-54-validation-postgres` from the main checkout,
  then `git branch -d feat/issue-54-validation-postgres`.

All paths in the tasks below are relative to the worktree root `.worktrees/feat-issue-54-validation-postgres`.

**Coordination:** Issue #53 (Registration Lambda → PostgreSQL, sofia-m12) needs the same
VPC, security group, secret, packaging, and connection code. Task 1 and Task 2 below are
the shared parts. Land them first as a small PR, or agree with #53 on who owns them,
**before** either Lambda PR changes `api_construct.py`.

---

## Facts from the code that shape this plan

| Fact | Where | Consequence |
| --- | --- | --- |
| RDS is private (`PubliclyAccessible: false`). It runs in subnets `nomad-private-a` and `nomad-private-b`. The VPC has no NAT gateway and no VPC endpoints. | `nomad_constructs/rds_template.yaml` | A Lambda in the VPC can reach RDS but **not** Secrets Manager. It needs an interface VPC endpoint, or credentials must come some other way. |
| `ManageMasterUserPassword: false`. No DB secret exists. The migrator gets the password in its invoke payload. | `rds_template.yaml`, `functions/db_migrator/handler.py` | A secret has to be created. The CDK stack must not store the password value. |
| VPC, subnet, SG, and host IDs are hardcoded in `stacks/migration_stack.py`. `MigrationConstruct` already shows the pattern: an imported SG with `allow_from` on 5432, plus local aarch64 pip bundling of `psycopg[binary]`. | `migration_construct.py` | Move these into shared modules and reuse them. Don't copy them. |
| `python_lambda_code()` only copies a directory. It does no dependency bundling. | `nomad_constructs/lambda_asset.py` | Extend it to support pip requirements and shared modules. |
| `NomadStack` creates `ApiConstruct` before `DatabaseConstruct`. | `stacks/nomad_stack.py` | Reorder the two and pass the DB access info into `ApiConstruct`. Construct IDs stay the same, so logical IDs don't change. |
| `validation`: `verdict ∈ {approved, needs_revision, declined}`; `feedback`, `probing_questions`, `next_steps` are `NOT NULL`; `UNIQUE(project_id)`; `reviewer_id NOT NULL → users`; `updated_by → users`; there's an `updated_at` trigger. | `0008_validation.up.sql` | The field mapping and the 409/404 behavior follow directly from the schema. |
| The frontend sends `decision ∈ {approved, needs-changes, rejected}`, plus `feedback`, `questions`, `nextSteps`. It picks POST or PATCH from `mockProjects[projectId].hasValidation`. | `ValidationForm.tsx`, `mock-projects.ts` | Map `needs-changes↔needs_revision` and `rejected↔declined`. The mock IDs (`project-123`) aren't UUIDs, so the frontend has to read `GET /validation/projects/{id}` to work end to end. |
| `users.email` is `NOT NULL`, `cognito_sub` is `UNIQUE`. | `0002_users.up.sql` | Upsert reviewers from the `sub`, `email`, and `name` claims. Reject the request if the `email` claim is missing. |
| A disposable Postgres harness exists (`backend/scripts/test-db.sh`, `migrated_dsn` fixture). | `backend/tests/db/conftest.py` | Integration tests reuse it. |

---

## AWS checks (profile `bp2`, user `blau2`, account 904233098281)

- Confirmed: `nomad-private-a` is us-east-1a (10.0.1.0/24) and `nomad-private-b` is us-east-1b (10.0.2.0/24). The only subnets in the VPC are these two. `nomad-rds-sg` allows 5432 only from `155.246.151.34/32`.
- **Not verifiable with `blau2`:** existing secrets (`secretsmanager:ListSecrets` denied), VPC endpoints (`ec2:DescribeVpcEndpoints` denied), and NAT gateways (`ec2:DescribeNatGateways` denied). The plan assumes none exist; the `cdk diff` in Task 10 will show whether CDK would create anything that already exists. Someone with broader access should confirm, and `blau2` will probably also lack permission to create secrets, so ask an account admin.

---

## Decisions (recommended defaults; confirm with the team)

1. **Credentials:** Store them in a Secrets Manager secret `nomad/db/app` (JSON `{username,password,host,port,dbname}`), created once out of band with the CLI. CDK imports it by name with `Secret.from_secret_name_v2` and grants `secretsmanager:GetSecretValue`. Add **one interface VPC endpoint** for `secretsmanager` in `nomad-private-a` with private DNS enabled. It costs about $7/month.
   - Alternatives I'm not recommending: IAM DB auth, which would mean editing the imported RDS instance (the issue says not to); or putting the password in a Lambda environment variable, which isn't secure.
   - Optional hardening: a least-privilege `nomad_app` role with DML on these tables only, instead of the `nomad` master user. Do it if time allows, as a follow-up migration plus a secret update.
2. **Eligibility:** A project can be validated when `status IN ('pending','under_review')`. Projects with `approved` or `declined` status still appear in GET results when they already have a validation, so a reviewer can view and update it. `draft` and `archived` projects are never shown, and requests for them return 404.
3. **Project status side effects:** Out of scope. Saving a validation does **not** change `projects.status`. Note this in the PR; it's a likely follow-up.
4. **Partial PATCH:** PATCH accepts any non-empty subset of the four fields. POST requires all four. Unknown fields return 400. All values are trimmed strings and must be non-empty. Each field has a 10,000-character limit.
5. **Response shape:** Keep the current envelope and swap in the persisted values:
   - POST `201 {projectId, action: "created", validation: <ValidationDTO>}`
   - PATCH `200 {projectId, action: "updated", validation: <ValidationDTO>}`
   - `ValidationDTO = {validationId, decision, feedback, questions, nextSteps, reviewerId, updatedBy, createdAt, updatedAt}`, using frontend vocabulary and ISO timestamps.
   - GET list `200 {projects: [ProjectDTO]}`; GET one `200 {project: ProjectDTO}`
   - `ProjectDTO = {projectId, name, description, supportType, needs, fundingMin, fundingMax, status, submittedAt, hasValidation, validation: ValidationDTO|null}`
6. **Frontend:** Do the smallest change that works: `ValidationForm` fetches `GET /validation/projects/{id}` instead of using `mockProjects`, then pre-fills the form and picks POST or PATCH from `hasValidation`. Delete `mock-projects.ts`. Check with the Validation frontend developer first. This isn't a redesign, so it stays in scope.

---

## File structure

- Create `infrastructure/nomad_constructs/network_ids.py`: the VPC, subnet, SG, and host constants that currently live in `migration_stack.py`. The migration stack imports them from here.
- Modify `infrastructure/nomad_constructs/database_construct.py`: add a `DatabaseAccess` value object (vpc, subnets, db SG, host, port, name, secret) and the Secrets Manager endpoint. **The CfnInclude template stays untouched.**
- Modify `infrastructure/nomad_constructs/lambda_asset.py`: `python_lambda_code(dir, *, requirements=(), shared=())` with local aarch64 bundling taken from `migration_construct._LocalBundling` and a custom asset hash. `migration_construct.py` switches to it, or keeps its own copy if that's lower risk.
- Create `infrastructure/functions/shared/db.py`: the connection helper shared with #53.
- Create `infrastructure/functions/shared/rds-global-bundle.crt`: copy of the migrator's file, or reference that file directly.
- Modify `infrastructure/nomad_constructs/api_construct.py`: the validation Lambda gets VPC, SG, secret grant, env vars, and bundled deps.
- Modify `infrastructure/stacks/nomad_stack.py`: reorder the constructs and pass `database.access`.
- Rewrite `infrastructure/functions/validation/main.py`: routing, validation, mapping, error handling.
- Create `infrastructure/functions/validation/repository.py`: all SQL.
- Modify `infrastructure/tests/test_validation_lambda.py`: unit tests with a fake repository.
- Modify `infrastructure/tests/test_validation_route.py` and `test_project_api_construct.py`: add CDK assertions.
- Create `backend/tests/db/test_validation_lambda_db.py`: integration tests against disposable Postgres.
- Create `backend/seeds/dev_validation_seed.sql` and add a `seed` action to `db_migrator`, so the dev RDS gets test users and projects.
- Modify the `frontend/app/(protected)/validation/[projectId]/*` files per Decision 6.

---

### Task 1: Shared DB access in CDK (coordinate with #53)

- [ ] Move the VPC, subnet, AZ, SG, and host constants from `stacks/migration_stack.py` to `nomad_constructs/network_ids.py`. Include both private subnets (`subnet-0855eb3b6313a0b17`/us-east-1a and `subnet-0b2ac62812d715782`). The second subnet is `us-east-1b` (confirmed in AWS).
- [ ] In `DatabaseConstruct`, build a `DatabaseAccess`:
  - `ec2.Vpc.from_vpc_attributes(...)` with the private subnets, as in `MigrationConstruct`.
  - `db_sg = ec2.SecurityGroup.from_security_group_id(..., mutable=True)`.
  - `secret = secretsmanager.Secret.from_secret_name_v2(self, "AppDbSecret", "nomad/db/app")`.
  - An endpoint SG that allows 443 from the VPC CIDR, and `ec2.InterfaceVpcEndpoint(service=SECRETS_MANAGER, subnets=[private-a], private_dns_enabled=True)`.
  - `allow_lambda(fn_sg)`: `db_sg.connections.allow_from(fn_sg, Port.tcp(5432))`. This emits a separate `AWS::EC2::SecurityGroupIngress` and does not modify `EC2SecurityGroup`.
- [ ] `NomadStack`: create `DatabaseConstruct` first and pass `database.access` to `ApiConstruct`.
- [ ] Extend `python_lambda_code` with `requirements=("psycopg[binary]>=3.2,<4", "typing_extensions>=4.6")` and `shared=[FUNCTIONS_ROOT/"shared"]`. Both get copied into the bundle root. Use a custom hash over the source files and requirements so `cdk diff` stays stable. Leave the no-requirements path unchanged, so the other Lambdas keep their asset hashes.
- [ ] Test (`test_database_construct.py`): `EC2SecurityGroup` and `RDSDBInstance` properties are byte-identical to the template. There's exactly one `SecurityGroupIngress` on 5432 into `sg-0b0e91786528e3f12`, and one `secretsmanager` endpoint.

### Task 2: Shared connection helper `functions/shared/db.py`

- [ ] `get_connection()` reads `DB_SECRET_ARN` (or the name), `DB_HOST`, `DB_PORT`, and `DB_NAME`. It fetches the secret once per container with boto3 and caches it, then connects with `psycopg.connect(..., connect_timeout=5, sslmode="verify-full", sslrootcert=<bundled crt>, options="-c statement_timeout=5000")`.
- [ ] Reuse one module-level connection across warm invocations. Before each use, check that it isn't `closed` or `BROKEN`; if it is, reconnect once.
- [ ] Add a `transaction()` context manager: `with conn.transaction():`, roll back on any exception, never autocommit writes.
- [ ] Define `DatabaseUnavailable` for connect and timeout errors. The handler maps it to 503.
- [ ] Support `DATABASE_URL` for tests: when it's set, skip Secrets Manager and TLS so tests can hit local Postgres.
- [ ] Unit test: secret caching, reconnect on a broken connection, and that the password never appears in logs or exceptions.

### Task 3: Wire the Validation Lambda in `api_construct.py`

- [ ] Add a `database: DatabaseAccess` parameter. Create `ValidationLambdaSecurityGroup` with `allow_all_outbound=False`, plus egress 5432 to the DB SG and 443 to the endpoint SG.
- [ ] Set `vpc`, `vpc_subnets` (private-a and private-b), `security_groups`, and `allow_public_subnet=False` on `ProjectValidationLambda`. Keep the construct ID so the logical ID doesn't change.
- [ ] Add the role policy: `AWSLambdaVPCAccessExecutionRole` (CDK adds it automatically when you pass `vpc`; assert it in a test) and `database.secret.grant_read(validation_lambda_role)`.
- [ ] Env: `DB_HOST`, `DB_PORT=5432`, `DB_NAME=postgres`, `DB_SECRET_ARN`, `FRONTEND_ORIGIN`. Use `FRONTEND_ORIGIN` in `_response` instead of the hardcoded `http://localhost:3000`.
- [ ] Set the timeout to 15 seconds to cover a VPC cold start plus the secret fetch plus the TLS handshake.
- [ ] **Leave the Registration Lambda unchanged.** `test_registration_lambda_has_only_basic_execution_permissions` must still pass. #53 changes that test.
- [ ] CDK tests: the validation Lambda has `VpcConfig` with the expected subnets, its SG egress is limited to 5432 and 443, the role can read only that secret, and all four routes still use the same Cognito authorizer (the existing test).

### Task 4: Repository layer `functions/validation/repository.py`

All SQL uses `%s` parameters. Each function takes a connection; the handler owns the transaction.

- [ ] `upsert_reviewer(conn, sub, email, name) -> user_id`:
  `INSERT INTO users (cognito_sub,email,name) VALUES (%s,%s,%s) ON CONFLICT (cognito_sub) DO UPDATE SET email=EXCLUDED.email, name=COALESCE(EXCLUDED.name, users.name) RETURNING user_id`.
- [ ] `list_projects(conn)`: `projects LEFT JOIN validation USING (project_id)`, filtered by `status IN ('pending','under_review') OR v.validation_id IS NOT NULL`, excluding `draft` and `archived`, ordered by `submitted_at DESC NULLS LAST`.
- [ ] `get_project(conn, project_id)`: the same join and filter for one row, or `None`.
- [ ] `get_project_for_update(conn, project_id)`: `SELECT status FROM projects WHERE project_id=%s FOR SHARE` to check eligibility inside the write transaction.
- [ ] `insert_validation(conn, project_id, reviewer_id, fields) -> row`: `INSERT ... RETURNING *`. Catch `psycopg.errors.UniqueViolation` on `uq_validation_project_id` and raise `ValidationExists`. This handles the race correctly, unlike a check followed by an insert.
- [ ] `update_validation(conn, project_id, updated_by, fields) -> row | None`: build `UPDATE validation SET <col>=%s, ..., updated_by=%s WHERE project_id=%s RETURNING *` from a **fixed allowlist** of column names, never from client keys. Never touch `reviewer_id`. The `updated_at` trigger sets the timestamp.

### Task 5: Handler rewrite `functions/validation/main.py`

- [ ] Keep `_claims` and `_groups` and the 401/403 checks exactly as they are. They run before any DB work, so unauthorized requests never open a connection.
- [ ] Read reviewer identity **only** from the claims: `sub` (required, otherwise 401) and `email` (required, otherwise 403 with "Reviewer email is required"), plus optional `name`. Ignore any `reviewerId`, `userId`, or `role` in the body. Body allowlisting rejects them, so they return 400.
- [ ] Validate `projectId` with `uuid.UUID(...)`. A malformed ID returns 404 "Project not found." It doesn't leak a format error and matches the current behavior for unknown IDs.
- [ ] Body parsing: keep the current 400 for non-JSON and non-object bodies. Then apply the field rules from Decision 4. Decision mapping:
  `DECISION_TO_VERDICT = {"approved":"approved","needs-changes":"needs_revision","rejected":"declined"}`, and the reverse for responses. An unknown decision returns 400.
- [ ] Routes:
  | Method + resource | Behavior |
  | --- | --- |
  | `GET /validation/projects` | `200 {projects}` |
  | `GET /validation/projects/{projectId}` | `200 {project}`; 404 if the project is missing or ineligible |
  | `POST …/{projectId}` | One transaction: upsert reviewer → lock and check the project (404 if missing or ineligible) → insert. Returns 201, or 409 "Validation report already exists." |
  | `PATCH …/{projectId}` | One transaction: upsert reviewer → update. Returns 200, or 404 "Validation report not found." |
  | anything else | 405 `{"message": "Method not allowed."}` (replaces the current 200 echo) |
- [ ] Error mapping: `DatabaseUnavailable` returns 503. Any other exception is logged with `LOGGER.exception`, without the body or the secret, and returns a generic 500, following the Registration Lambda pattern. Responses never include SQL or exception text.
- [ ] Inject the dependencies with `handler = make_handler(repository, get_connection)` so unit tests can pass fakes without a database.
- [ ] Remove `MOCK_PROJECT_IDS` and `MOCK_VALIDATION_PROJECT_IDS`.

### Task 6: Unit tests `infrastructure/tests/test_validation_lambda.py`

Rewrite the tests around a fake repository. Keep the existing auth tests, and switch their project IDs to UUIDs.

- [ ] Allowed and denied groups on all four routes (keep the existing matrix); missing claims return 401; the DB is never called on 401 or 403.
- [ ] POST happy path: the fake receives `verdict="needs_revision"` and `probing_questions` and `next_steps` mapped correctly; the response is in frontend vocabulary; returns 201.
- [ ] POST duplicate returns 409. POST to a missing, ineligible, or non-UUID project returns 404.
- [ ] PATCH happy path passes `updated_by` = the caller's user ID and leaves `reviewer_id` unchanged. PATCH on a missing report returns 404. An empty PATCH body returns 400.
- [ ] Malformed JSON, non-object JSON, missing fields on POST, blank strings, an unknown decision, unknown keys (including `reviewerId`), and over-length strings all return 400.
- [ ] A body `reviewerId` or `cognito:groups` never reaches the repository.
- [ ] A DB outage returns 503; an unexpected error returns 500 with a generic message.
- [ ] The CORS header comes from `FRONTEND_ORIGIN`.

### Task 7: Integration tests `backend/tests/db/test_validation_lambda_db.py`

They use `migrated_dsn` and `TEST_DATABASE_URL` (`backend/scripts/test-db.sh start`). The Lambda module is loaded by path, as the existing unit tests do. `DATABASE_URL` points it at the test DB.

- [ ] Fixture: seed per test inside an isolated database, or truncate the tables. Seed two users, plus projects in `draft`, `pending`, `under_review`, and `archived`, one of which already has a validation.
- [ ] Tests:
  - List returns only eligible projects, with `hasValidation` and `validation` populated correctly.
  - GET by UUID works for a project with a validation and one without; a nonexistent UUID returns 404.
  - POST, then a fresh connection: `SELECT` shows the persisted row with `reviewer_id` = the upserted user for the caller's `sub`.
  - A second POST returns 409, and the table still has one row.
  - PATCH by a **different** reviewer sets `updated_by` to that reviewer, leaves `reviewer_id` unchanged, and moves `updated_at` forward.
  - PATCH on a project with no validation returns 404, and no row is created.
  - Decision round trip for all three values.
  - Rollback: monkeypatch `insert_validation` to raise after `upsert_reviewer` for a **new** `sub`. Expect 500, and assert that neither a `users` row nor a `validation` row was committed.
  - Persistence across requests: separate handler invocations, with the cached connection reset between them, see the same data.
  - A first-time reviewer gets a new `users` row; a repeat reviewer reuses it, and an email change is applied.
- [ ] Add a "Validation Lambda" section to `backend/migrations/README.md` covering how to run these tests.

### Task 8: Dev seed data

- [ ] `backend/seeds/dev_validation_seed.sql` is idempotent. It inserts fixed-UUID dev projects (`ON CONFLICT DO NOTHING`) in `pending` and `under_review` status, created by a placeholder dev user. It inserts no validations.
- [ ] Add `{"action":"seed","confirm":"dev-data","password":...}` to `db_migrator/handler.py` and bundle the seed file. Test it in `test_db_migrator_handler.py`. Use this action because RDS can't be reached from outside the VPC.
- [ ] When #53 lands, real registrations replace the seed. The seed rows can be deleted by their fixed UUIDs.

### Task 9: Frontend wiring (Decision 6, minimal)

- [ ] `ValidationForm`: once access is `allowed`, call `GET {base}/validation/projects/{id}` with the ID token. Handle loading, 404 ("Project not found"), and errors. Pre-fill the form from `project.validation`. Choose PATCH when `hasValidation` is true, otherwise POST. After a successful POST, switch to PATCH mode.
- [ ] Delete `mock-projects.ts` and update `ValidationForm.test.tsx` to mock the GET.
- [ ] `npm test` and `npm run lint` in `frontend/`.

### Task 10: Verification and deployment

- [ ] Rebase on the latest remote first (`git fetch origin && git rebase origin/main`), then `cd infrastructure && python -m pytest tests` (all of them, including the unchanged registration, auth, and migration tests).
- [ ] `cd backend && eval "$(scripts/test-db.sh start)" && uv run pytest`, then `scripts/test-db.sh stop`.
- [ ] `npx cdk synth NomadStack`, then `npx cdk diff NomadStack`. The expected diff contains only these changes:
  - `+` Validation Lambda SG, SG ingress on `sg-0b0e…`, endpoint SG, `secretsmanager` interface endpoint, IAM policy for the secret.
  - `~` `ProjectValidationLambda`: `VpcConfig`, env vars, timeout, code asset; `ValidationLambdaExecutionRole` managed policies.
  - **No** changes to `RDSDBInstance`, `EC2VPC`, `EC2Subnet*`, `EC2SecurityGroup`, the subnet group, Cognito, or the registration resources. Paste this diff into the PR.
- [ ] Deployment steps for the PR description:
  1. `aws secretsmanager create-secret --name nomad/db/app --secret-string file://<mode-600 tmp>` (never put the password on the command line or in the repo).
  2. `npx cdk deploy NomadStack`.
  3. Seed: invoke the migrator with `seed`. This needs `-c deploy_migrator=true`; destroy the migrator stack afterwards.
  4. Smoke test with a dev TechnicalStaff token: `GET /validation/projects` → `POST` → `GET` (shows the validation) → `PATCH` → `GET` (shows `updatedBy`). A Founders token gets 403.
- [ ] The PR body lists test output, the CDK diff, smoke-test requests and responses with tokens redacted, and the open follow-ups (project status transitions, the `nomad_app` least-privilege role).

---

## Acceptance-criteria mapping

| Criterion | Evidence |
| --- | --- |
| Connects to the existing RDS over the private VPC | Task 3 CDK tests and the smoke test |
| Shared DB utilities are reused | Tasks 1–2 (`DatabaseAccess`, `functions/shared/db.py`), shared with #53 |
| Mocks removed | Task 5; grep shows no `MOCK_` |
| List and retrieve return persisted records | Task 7 list and GET tests |
| Insert, retrieve, and update work | Task 7 POST, GET, and PATCH tests |
| Reviewer association and attribution are preserved | Task 7 `reviewer_id` and `updated_by` tests |
| Duplicate returns 409; missing returns 404 | Tasks 6 and 7 |
| Only Admin, TechnicalStaff, and Mentors have access | Task 6 group matrix |
| Endpoints are preserved | `test_validation_route.py` unchanged and passing |
| Field mapping is correct | Task 6 and Task 7 decision round trip |
| Atomic writes | Task 7 rollback test |
| CDK diff shows no unintended changes | Task 10 diff in the PR |
| End-to-end reviewer flow works | Task 10 smoke test (plus Task 9 for the UI) |

## Risks

- **VPC cold start and the endpoint:** If the Secrets Manager endpoint is missing or misconfigured, the Lambda hangs until it times out. `connect_timeout` and the 15-second timeout keep that bounded. Test the smoke flow right after deploy.
- **Asset hash churn:** The new bundling must not change the asset hashes of the other Lambdas. Keep the no-requirements path identical.
- **Conflicting #53 changes to `api_construct.py` and `nomad_stack.py`:** Merge Tasks 1–2 first, or rebase onto whichever lands first.
- **Connection count:** `db.t4g.micro` has about 80 connections. One connection per warm container is fine at this scale. If concurrency grows, consider RDS Proxy (out of scope).
