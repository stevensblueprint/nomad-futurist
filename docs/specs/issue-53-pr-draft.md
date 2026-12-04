# PR Description

> **Merge order:** this PR and [#60](https://github.com/stevensblueprint/nomad-futurist/pull/60) both use migration 0011. Whichever merges second renames its migration to the next number, and its database tests must pass on the rebased branch first.

## Summary

Addresses #53.

Replaces mock registration responses with PostgreSQL persistence. Founders can create, retrieve, update, and submit their projects. Creation and primary-Founder association share a transaction; ownership checks, staff read access, and idempotency are enforced by the API.

**Layout**

- `backend/migrations/`: migration 0011 adds project URLs and idempotency records, and renames `pending` to `submitted` to match the dashboard.
- `infrastructure/functions/registration/`: persisted operations, Secrets Manager credentials, and verified TLS using the RDS certificate bundle.
- `infrastructure/nomad_constructs/`: private networking, ARM64 driver packaging, Cognito authorization, and CORS.
- `backend/tests/db/` and `infrastructure/tests/`: schema, persistence, ownership, rollback, and validation coverage.

## Validation

- Infrastructure tests: 110 passed, plus 81 subtests.
- Database tests: 294 passed on disposable PostgreSQL 18, including status migration, rollback, and the extended `verify.py` checks.
- Frontend tests: 85 passed; lint, TypeScript, and production build passed.
- `cdk synth NomadStack` and live `cdk diff NomadStack --no-change-set`: completed; no RDS/VPC replacement shown.
- `git diff --check`: passed.

Regression tests confirm Admin reads succeed without granting mutation access, invalid drafts remain drafts, and funding overflow returns 400 instead of 500.

Manual API checks reached placeholder behavior: GET/PATCH/submit returned route acknowledgments, invalid updates and repeated submission returned 200, and identical idempotent creates returned different IDs with 201. Persistence is not verified; rerun the manual checks after deploying this branch. Browser automation was unavailable.

## Deploy steps

The API in the shared environment still returns mock responses until this is deployed.

1. Back up the database, then apply migration 0011 (`backend/migrations/README.md`) and run `check` and `verify`.
2. Create a Secrets Manager secret in `us-east-1` with `username` and `password` for a database user. A customer-managed KMS key also needs a decrypt grant.
3. From `infrastructure/`, run `npx cdk diff NomadStack --no-change-set`, then deploy with the secret ARN. Confirm the parameter name in the synthesized template. Supply the ARN, never the password:

   ```bash
   npx cdk deploy NomadStack \
     --parameters 'NomadStack:ApiRegistrationDbSecretArnEDFB1059=<full-secret-arn>'
   ```

4. Smoke test with a dev account: create, GET, PATCH, submit, cross-Founder rejection, Admin read-only access, and a retry with the same `Idempotency-Key`. Record the results in this PR.

Before deploying, coordinate the Secrets Manager endpoint with the Validation Lambda developer so we do not create a duplicate, and check the Post-Confirmation Lambda asset change in the diff.

## Notes

- With the persistence rollout, change the hard-coded registration success message from “Your request was processed. The project has not been saved yet.” to “Your project has been saved as a draft.” Open PRs #45, #51, #56, and #60 do not change this message.
- Registration uses migration 0011, the same number as PR #60's application role migration. The runner rejects duplicate numbers, so the second PR to merge must renumber.
- Migration 0011 converts `pending` projects to `submitted`. Pause submissions during the schema and handler switch; older handlers that write `pending` are incompatible.
- Rolling back 0011 undoes its steps in reverse order: it restores `pending`, then drops the idempotency table and project URLs, which deletes that data. Back up first and coordinate the rollback with the handler.
