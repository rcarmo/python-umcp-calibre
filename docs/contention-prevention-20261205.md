# Preventing extra library handles and duplicate admission

## Scope and status

Released in plugin 0.3.6, schema 2 and toolset 11, from merge commit `692fe8c`. The patch was developed from `48a7287` and tested before release; the tests below are pre-release evidence.

The RCA that prompted this work recorded an allocator `free(): invalid pointer` after metadata-backup `BusyError`s, with a metadata/notes transaction near the exit and sustained NAS I/O wait. This patch does **not** identify the invalid-free caller or establish that the bridge caused the crash. It removes a concrete extra-handle contention path and makes ambiguous copy/move submissions safe to reconcile.

## Changes

- Copy worker shares `gui.current_db` and calls `gui.library_broker.get_library(destination)` as native Copy To Library does. No additional source LibraryDatabase open, no worker close of source/destination. Missing broker fails closed; there is no independent-handle fallback.
- While a bridge copy/move is active, other bridge library mutations/import submissions are rejected with ACTIVE_JOB_CONFLICT. Native backup, annotations, Auto Add and external writers are not globally disabled.
- After destination verification, a move rechecks source title/authors/identifiers, format hashes, cover and extra files under its source write lock before native trash removal. Changed source is retained. Destination verification and existing partial/cancellation guards remain.
- Optional `request_id` on MCP copy/move. Durable admission in `calibre-umcp-requests.sqlite` in Calibre configuration precedes Qt dispatch. Same ID and arguments returns the original admission response, including its original job ID. Different arguments fail `REQUEST_ID_CONFLICT`. While an admission has no stored outcome, the same ID fails `REQUEST_OUTCOME_PENDING`; after a restart, unresolved admissions stay in that state rather than replaying. Receipt storage failure prevents dispatch.
- Qt dispatch wait is 10 seconds, not 600. `GUI_DISPATCH_PENDING` explicitly says the queued operation may execute later. This is a bounded status/error change, not a storage-performance fix. There is no longer timeout, retry loop or restart automation.

## Client contract

Generate one stable request ID per intended copy/move execution: 1–128 ASCII letters, digits, `-`, `_`, `.` or `:`. Preserve identical arguments and active guards on retry. A move preview and move execution need distinct IDs because their arguments differ. After an ambiguous network/GUI timeout, retry **the same** ID; do not generate a fresh ID. Once its job ID is known, poll that job. The replay response is its original admission snapshot, not live status; stored errors replay too.

Legacy unkeyed clients remain compatible but cannot safely retry without source/destination/job reconciliation.

Receipts are not automatically expired: forgetting an ID would permit duplicate replay. IDs should carry no secrets. Request records contain only a hash of arguments and the returned admission/error response. The SQLite file must be owned by the Calibre user with mode `0600`; symlink, hard-link, foreign-owner and group/world-accessible targets are rejected. Restarted unresolved records require operator reconciliation; this is intentionally fail-closed, not automatic recovery.

## Verification

- 166 unit tests pass, 9 skipped (optional platform/dependency cases). Regression cases: 8 simultaneous admissions execute once; delayed Qt callback after timeout; conflicting ID arguments; restart with unresolved/completed admissions; storage failure before dispatch; other bridge mutation/import blocked during copy; source changed before trash retained. Existing duplicate, cancellation, partial-copy and trash-failure coverage retained.
- Pinned Linux Calibre 9.15 runtime suite passes: real native JobManager/history, EPUB/PDF copy, merge_missing/replace, isolated export, loopback SMTP test sink and authenticated content server. These are disposable fixtures, not production deliveries.
- New native contention test copies 12 books while real annotation and notes writes and MetadataBackup OPF writes run. Representative final run: 84 annotation writes, 7 notes writes, 19 backups. A held shared-cache write lock blocks a copy, then copy succeeds after release. Native verified copy-before-trash completes and destination remains readable. External competing APSW write handles produce deterministic `BusyError` when one deliberately holds `BEGIN IMMEDIATE`; sharing caches does not eliminate all external contention.
- Separate Auto Add test confirms `.txt` probe eligibility under `auto_add_everything`, while an isolated drop folder is untouched by a library case-sensitivity probe. This does not reproduce the observed FileNotFound race or allocator crash; no Auto Add configuration is changed.
- Pre-release unit profiling: 166 tests, 0 failures/errors; about 38.4 seconds instrumented versus 6.3 seconds ordinary. Main cumulative cost was test bridge shutdown/thread joins (~24.6 seconds), not copy CPU. Do not shorten safe shutdown based on this synthetic harness. Raw captures automatically removed by the prerelease target; no justified production hotspot optimisation inferred.
- Independent review delegate timed out without findings; it supplies no review endorsement.

## Release deployment check

One Calibre 9.15 container installation was upgraded in place with `calibre-customize`. Health then reported plugin 0.3.6, schema 2 and toolset 11. Copy and move schemas listed `request_id`; authenticated MCP initialisation worked and anonymous initialisation returned HTTP 401. No production copy or move was submitted for the check.

The container's network-attached Btrfs configuration directory created the new receipt database with mode `0755`. The permission guard rejected it, so MCP did not start. The operator tightened that empty file to `0600` and restarted Calibre; MCP then started. The guard was not changed.

## Limits and later work

The local NVMe-backed VM is not the NAS/Btrfs slow-I/O environment. Tests cover overlap/locking correctness, not NAS throughput or allocator stability. No native crash/backtrace reproduced. Extra DB opens still exist in export/email workers, outside this focused copy/move change. Native/library-broker lifecycle remains Calibre-owned. Real backup/annotation writes can still wait behind a large copy; the patch does not move arbitrary Calibre DB work off Qt or promise a responsive GUI during storage stalls.

Before upgrading, stop clients that submit mutations, reconcile uncertain bridge jobs and keep a plugin/configuration backup. A separate Auto Add drop directory outside managed libraries is a separate configuration change. Do not remove a retained SQLite super-journal or treat it as a live lock without a separate investigation.
