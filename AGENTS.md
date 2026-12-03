# evo-lms-activity-sdk: agent guidance

Public repo. Two packages in one tree: `python/` (`evo-lms-activity-sdk`, backend base for an
activity service) and `js/` (`@evo-lms/activity-sdk`, library for the frontend bundle in the LMS
iframe). Code identifiers and comments in English.

## Public: what never goes in

Anyone can read this repo. Never commit a secret, a key, a token, an env file, infrastructure
configuration (hosts, ports, deploy files, runner setup) or an internal URL. Examples use public
domains or `example.com`.

## The contract is a copy

`contracts/activity-sdk.contract.json` is a byte-for-byte copy of the owner snapshot in
evo-lms-django (`contracts/activity-sdk.contract.json`, seam `activity-sdk-contract`). Do not edit
it here: change the owner first, then copy the new snapshot over this file. The harness checker
(`lms check seams`, `scripts/seams/activity_sdk.py` of evo-lms-harness) goes red when the two
differ. `CONTRACT_VERSION` in both packages names the contract version they target.

## Test

- Python: `cd python && pip install -e '.[test]' && pytest`
- JS: `cd js && yarn test` (Node's built-in test runner, no dependencies)

## CI

`.github/workflows/ci.yml` runs both on GitHub-hosted runners. Do not set the `CI_RUNNER` repo
variable: the cluster's self-hosted runners are for private repos only.
