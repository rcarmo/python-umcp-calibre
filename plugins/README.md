# Calibre µMCP Plugin

This Interface Action plugin runs `umcp.MCPServer` inside the Calibre GUI process, which lets MCP clients work against the active library without a sidecar writing around `metadata.db`.

## Building The ZIP

```sh
make build
```

The resulting `<resolved PROJECT_TMP_ROOT>/build/calibre-umcp-plugin.zip` contains the plugin package files (`__init__.py`, `bridge.py`, `config.py`, `mcp.py`, `ui.py`, `task_history.py` and `request_receipts.py`), Calibre's `plugin-import-name-calibre_umcp_plugin.txt` namespace marker, and `umcp.py` plus `umcp_shared.py`. The last two are copied from the canonical runtime under `src/calibre_umcp` during packaging and removed from the plugin source directory afterwards.

## Installing In A Container

linuxserver/calibre runs the profile as `abc`, so install the ZIP with matching ownership:

```sh
s6-setuidgid abc calibre-customize -a "$PROJECT_TMP_ROOT/build/calibre-umcp-plugin.zip"
```

Restart Calibre. The plugin tries to start MCP about a second after initialisation, once it can resolve the active library. If that does not happen -- usually because the bind or token settings still need fixing -- the `µMCP Bridge` menu exposes Status, Configure, Stop and Start actions for a manual retry.

After an upgrade, check `GET /health` for the expected plugin, schema and toolset versions. Version 0.3.6 reports schema 2 and toolset 11.

For installations without a checkout, `plugins/install-from-gitea.sh` fetches the nine source files, adds the Calibre namespace marker, builds `<resolved PROJECT_TMP_ROOT>/build/calibre-umcp-plugin.zip` and installs it with `calibre-customize`. Despite the script name, its default `SOURCE_BASE` points at the repository's raw GitHub URL unless you override it.

Override `SOURCE_BASE`, `CALIBRE_USER` or `CALIBRE_GROUP` when needed. The script accepts `PROJECT_TMP_BASE` (appending `/calibre-umcp`) and a compatible explicit `PROJECT_TMP_ROOT`; both must agree when supplied. CI falls back through `RUNNER_TEMP`, the original `TMPDIR`, and system temp, while local use prefers `/workspace/tmp` and then system temp. `WORK` and `OUT` may only select paths within the resolved `runs/` and `build/` hierarchy.

## Binding And Authentication

The safe default is loopback:

```sh
CALIBRE_UMCP_BRIDGE_HOST=127.0.0.1
CALIBRE_UMCP_PORT=9000
```

Docker or LAN clients need an explicit bind and token:

```sh
CALIBRE_UMCP_BRIDGE_HOST=0.0.0.0
CALIBRE_UMCP_PORT=9000
CALIBRE_UMCP_BRIDGE_TOKEN=<long-random-token>
```

The plugin publishes Streamable HTTP at `POST /mcp` and a small unauthenticated `GET /health` endpoint. A non-loopback bind is refused without `CALIBRE_UMCP_BRIDGE_TOKEN`. If a token is configured at all, clients send `Authorization: Bearer <token>` on `/mcp`, even on loopback.

`CALIBRE_UMCP_CONTENT_SERVER_ADVERTISED_HOST` may provide a hostname or IP address (without scheme, port, or path) when Calibre's authenticated content server binds to a wildcard address. Without it, `content_server_status_readonly()` returns no URL and the stable reason code `ADVERTISED_CONTENT_SERVER_HOST_NOT_CONFIGURED`.

`CALIBRE_UMCP_AUDIT_PATH` may point to a redacted JSONL audit file for bridge job records. The UI also stores an in-memory audit retention value between 10 and 10000 records, defaulting to 500. Long-running native work still appears in Calibre's own Jobs UI; `list_bridge_jobs_readonly()` is the bridge ledger.

MCP clients should reconnect and refresh `tools/list` after plugin upgrades whenever `toolset_version` changes; gateways may otherwise retain an older tool catalogue.

## Native Task History

The native task tools observe Calibre's GUI JobManager, including scheduled downloads and automatic email jobs:

- `list_native_tasks_readonly(limit=50, offset=0, status="", query="")` lists retained tasks. The page limit is 200.
- `get_native_task_readonly(task_id)` returns one task's status and metadata.
- `get_native_task_log_readonly(task_id, offset=0, limit=4000)` reads a redacted log page. Offsets count Unicode characters; the page limit is 16,000.

GUI signals and a one-second timer capture jobs while the bridge runs. History is retained for 30 days, capped at 2,000 records and 32 KiB of log text per task. Redacted records persist in `calibre-umcp-task-history.sqlite` in Calibre's configuration directory, with mode 0600. Persistence failures leave live history available and report an error in the list response. Tasks still queued or running when Calibre exits become `interrupted` after restart.

Task identifiers are separate from bridge job identifiers. A bridge link requires an explicit object identity match. Completed task status does not establish SMTP acceptance or Kindle delivery. Logs removed before observation cannot be recovered; no book association is inferred from descriptions. Protocol transcript lines, credentials, recipients and paths are redacted before persistence.

## Copy And Move Request Receipts

`copy_books_to_library_mutation` and `move_books_to_library_mutation` accept an optional `request_id`. The bridge stores the ID, a hash of the arguments and the admission response in `calibre-umcp-requests.sqlite` before it dispatches work to the GUI thread. Retrying the same ID and arguments returns the original admission response, so an ambiguous timeout does not start a second job. The README describes the [client retry rules](../README.md#retrying-copy-and-move).

The receipt database lives in Calibre's configuration directory. The Calibre user must own it, it must have one link and its mode must be `0600`; otherwise MCP does not start. Some network or Btrfs-backed configuration directories ignore the requested mode. Stop Calibre, verify ownership and tighten only that file with `chmod 600`. Receipts are not expired automatically.

While a bridge copy or move runs, other bridge mutations and imports return `ACTIVE_JOB_CONFLICT`. Bridge calls wait 10 seconds for the GUI thread and then return `GUI_DISPATCH_PENDING`; the queued operation may still run.

## Attachment Staging

Attachment transfer is separate from arbitrary filesystem access. In **Configure bridge**, set an **Attachment staging root** (normally below a configured import root), maximum attachment size and expiry. The UI permits 1 byte–1 GiB attachments and expiries from 60 seconds to 24 hours. Each decoded base64 chunk is limited to 8 MiB.

With mutations enabled, clients upload a file through `begin_import_attachment_mutation`, bounded `append_import_attachment_mutation` calls and `finalize_import_attachment_mutation`. The final SHA-256 must match the declared digest. Finalisation returns a short-lived, one-time `staged_handle` for exactly one `add_book_mutation` or `add_book_format_mutation` request. The bridge deletes the file after consumption; it removes incomplete or checksum-failed uploads immediately and prunes expired files on later staging operations. `stage_import_attachment_mutation` is the one-call convenience tool for modest files.

The staging tools require the same mutation policy and optional active-library generation guards as the other mutation tools. Staging itself does not alter the library. The bridge records opaque handles and file names in its job/audit views; it does not return staging paths or attachment content.

## Scheduled News

`list_scheduled_news_readonly()` reports metadata for configured and bridge-disabled recipes: URN, title, enabled state, current or retained prior schedule, last-download marker, issue retention, tags and title-tag setting. It excludes recipe source, account credentials and downloaded content.

`download_scheduled_news_mutation(urn)` accepts only an existing `builtin:` or `custom:` scheduled recipe. One active bridge job per URN is permitted. The bridge queues Calibre's existing `FetchNewsAction` and `Scheduler` path, then briefly processes queued Qt events because Calibre 9.15 delivers `start_recipe_fetch` asynchronously; it correlates the resulting native job by URN before reporting success. Calibre's JobManager performs recipe execution, `add_news`, issue retention, sync and configured e-mail handling. A job record includes a redacted, 4,000-character native log excerpt after the native job completes or fails.

`update_scheduled_news_schedule_mutation(urn, days_of_week, hour, minute)` changes only an already-configured weekly schedule through the live `RecipeModel.schedule_recipe()` method. Day indexes are Monday `0` through Sunday `6`. The bridge verifies the resulting live schedule and unchanged identity, last-download and customization metadata, rolling the schedule back if verification fails.

`disable_scheduled_news_mutation(urn)` disables a known recipe's future recurrence through the running GUI's `RecipeModel.un_schedule_recipe()` method. It rejects queued or running downloads, retains the prior schedule and last-download marker in bridge preferences, and verifies that the recipe remains registered but unscheduled. The recipe source, account data, customisation and existing Calibre books are unchanged. Disabled recipes remain visible through `list_scheduled_news_readonly()` with `enabled=false`, `previous_schedule_type` and `previous_schedule`. Repeating a disable reports `changed=false`; an unknown recipe reports `NEWS_RECIPE_UNKNOWN`. This release does not include a re-enable mutation.

## Read-Only Quality Assessment

The MCP-only quality workflow adds `get_book_formats_readonly`, `inspect_book_format_readonly`, `assess_book_quality_readonly` and `compare_book_quality_readonly`. The first release deeply inspects EPUB only. It reports path-free size and modification metadata, container validity, embedded metadata agreement, cover and TOC structure, bounded text metrics and explainable scoring reasons.

Inspection never returns ebook text or internal paths. Files, archive entries, expanded size, scanned content and elapsed time are bounded; unsupported formats, missing files, read failures and exceeded limits use stable structured error codes. Assessment and comparison degrade safe inspection failures into penalized `grade: unknown` results with machine-readable `inspection_errors`, rather than aborting duplicate triage. All database access remains library-broker-backed and the visible GUI library is never switched implicitly.

Cross-library duplicate matching scans one source chunk against one target-library segment per call. Use `next_cursor` unchanged with the same arguments until it becomes null. `source_scanned`, `source_total_known`, `target_libraries_scanned`, `target_books_scanned` and `candidate_queries` expose bounded progress without revealing paths.

## Mutation Gate And Current Limits

Mutation tools only appear when the runtime is exactly Calibre 9.15.0, a token has been saved in the plugin UI, and mutation discovery is explicitly enabled there. An environment-only token can enforce HTTP auth, but it does not enable mutations by itself, and a different override token disables mutation discovery. In container deployments that means `CALIBRE_UMCP_BRIDGE_TOKEN` is not enough on its own: save the same token in the plugin UI and check Enable implemented mutation tools if you want `capabilities_mutation()` to appear.

Import and replacement paths are confined to configured roots. Attachment staging is opt-in and constrained to its dedicated UI-configured root; files have a bounded size, expiry, SHA-256 validation and one-time handles. Exports stay under configured export roots. Destination libraries use an exact UI allowlist. E-mail can only use a recipient already configured in Calibre, and only a format already enabled for that recipient.

`content_server_status_readonly()` reports only an existing authenticated content-server base URL, and only when the server is running on a concrete advertised host. Wildcard binds, disabled auth and temporary public links stay out of scope.

Permanent deletion, arbitrary recipients, implicit e-mail conversion, public temporary links and device actions are unavailable. Moves use Calibre trash only after a verified copy and a source recheck. The obsolete singular copy and move methods are rejected, and the older `/rpc` helper in `bridge.py` is not the published plugin endpoint.
