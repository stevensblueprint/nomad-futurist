# PR Description

## Summary

Addresses #53.

Replaces mock registration responses with PostgreSQL persistence. Founders can create, retrieve, update, and submit their projects. Creation and primary-Founder association share a transaction; ownership checks, staff read access, and idempotency are enforced by the API.

**Layout**

- `backend/migrations/` — migration 0011 adds project URLs and idempotency records; updates schema verification.
- `infrastructure/functions/registration/` — persisted operations, Secrets Manager credentials, and verified TLS using the RDS certificate bundle.
- `infrastructure/nomad_constructs/` — private networking, ARM64 driver packaging, Cognito authorization, and CORS.
- `backend/tests/db/` and `infrastructure/tests/` — schema, persistence, ownership, rollback, and validation coverage.

## Validation

- Infrastructure tests — 110 passed, plus 81 subtests.
- Database tests — 293 passed on disposable PostgreSQL 17.
- Frontend tests — 108 passed; lint, TypeScript, and production build passed.
- `cdk synth NomadStack` and live `cdk diff NomadStack --no-change-set` — completed; no RDS/VPC replacement shown.
- `git diff --check` — passed.

Regression tests confirm Admin reads succeed without granting mutation access, invalid drafts remain drafts, and funding overflow returns 400 instead of 500. Frontend and CDK checks preceded these handler-only fixes; Python suites were rerun afterward.

Browser automation was unavailable. Deployed Founder verification and testing against PostgreSQL 18 remain pending.

## Deployment

Not yet deployed.

1. Coordinate networking with the Validation Lambda developer. If a Secrets Manager endpoint with private DNS already exists, update the construct to reuse it.
2. Back up the database and apply migration 0011 using `backend/migrations/README.md`; run `check` and `verify` before deploying the handler.
3. Prepare a Secrets Manager secret in `us-east-1` with `username` and `password` for an authorized database user. A customer-managed KMS key also needs a decrypt grant.
4. From `infrastructure/`, activate `.venv`, confirm the AWS account/profile, and review:

   ```bash
   aws sts get-caller-identity
   npx cdk synth NomadStack
   npx cdk diff NomadStack --no-change-set
   ```

5. Investigate the Post-Confirmation Lambda asset change shown in the diff, then deploy with the secret ARN:

   ```bash
   npx cdk deploy NomadStack \
     --parameters 'NomadStack:ApiRegistrationDbSecretArnEDFB1059=<full-secret-arn>'
   ```

   Confirm the parameter name in the synthesized template. Supply the ARN, never the password.

6. With development accounts, verify create → separate GET → PATCH → submit, cross-Founder rejection, Admin read-only access, and retries using the same `Idempotency-Key`. Record the results in the PR.

## Notes

- Keep migration 0011 applied during an application rollback; its down migration deletes project URLs and idempotency records.
