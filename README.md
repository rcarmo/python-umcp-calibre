# python-umcp-calibre

Calibre keeps its database, caches and filesystem state in the GUI process. `python-umcp-calibre` runs an MCP server in that process, so clients use Calibre's APIs and job machinery without opening `metadata.db` from a sidecar.

The current release is [v0.3.6](https://github.com/rcarmo/python-umcp-calibre/releases/tag/v0.3.6): plugin 0.3.6, schema 2 and toolset 11. It provides the plugin and an older read-only compatibility server. Mutations are tested against exactly Calibre 9.15.0; the plugin hides them on every other Calibre version.

## Changes in 0.3.6

| Change | Effect |
|---|---|
| Brokered copy and move | Workers share Calibre's current cache and use `gui.library_broker` for the destination. They no longer open extra source or destination `LibraryDatabase` handles. |
| Copy/move exclusion | While a bridge copy or move runs, other bridge mutations and imports fail with `ACTIVE_JOB_CONFLICT`. Native Calibre work and external writers are not blocked. |
| Optional `request_id` | Copy and move admissions can be recorded before dispatch, so a client can retry an ambiguous timeout without starting a second job. |
| Source recheck before trash | A move retains the source if its metadata, formats, cover or extra files changed after the destination was verified. |
| Shorter GUI dispatch wait | The bridge waits 10 seconds for the Qt thread, then returns `GUI_DISPATCH_PENDING`. Queued work is not cancelled. |

Version 0.3.5 added persistent native task history; it was not published as a separate GitHub release. See [native task history](docs/native-task-history.md) and [copy/move contention and retries](docs/contention-prevention-20261205.md).

## Process boundaries

| Component | Location | Interface | Library access |
|---|---|---|---|
| Calibre Interface Action plugin | `plugins/calibre_umcp_plugin/` | Streamable HTTP | Runs in the Calibre GUI process and uses the live database object |
| Read-only compatibility server | `src/calibre_umcp/server.py` | stdio or Streamable HTTP | Uses Calibre CLI commands, or the older JSON-RPC bridge when configured |
| JSON-RPC bridge helper | `serve_bridge()` in `plugins/calibre_umcp_plugin/bridge.py` | HTTP JSON-RPC | Kept for tests and older wiring; the plugin UI does not publish it |

Inactive-library reads use Calibre's `GuiLibraryBroker` handles. They do not switch the visible GUI library. Explicit library switching goes through Calibre's GUI action and requires a generation guard plus `SWITCH_LIBRARY:<alias>` confirmation.

## HTTP endpoints

| Server | Method and path | Authentication | Use |
|---|---|---|---|
| Released plugin | `POST /mcp` | Bearer token when configured | Streamable HTTP MCP endpoint |
| Released plugin | `GET /health` | None | Returns plugin, schema and toolset versions |
| Compatibility server | `POST /mcp` | Depends on the compatibility server deployment | Streamable HTTP MCP endpoint when started with `--http` |
| JSON-RPC helper | `POST /rpc` | Bearer token when configured | Older bridge protocol used by compatibility code and tests |
| JSON-RPC helper | `GET /health` | None | Basic helper-process liveness check |

The released plugin endpoint is `/mcp`. `CALIBRE_UMCP_BRIDGE_URL` belongs to the compatibility client and expects the older `/rpc` endpoint.

## Tool discovery

Start with `capabilities_readonly()`. Read `list_libraries_readonly()` before choosing a library, then search with a small result limit and fetch details for one selected book. Responses include `schema_version` and `toolset_version`; reconnect and refresh `tools/list` after either value changes.

### Read-only tools

| Tool | Inputs | Result |
|---|---|---|
| `capabilities_readonly` | None | Versions, limits, stable errors and a compact tool index |
| `describe_tool_readonly` | `tool_name` | Arguments and result notes for one exposed tool |
| `bridge_status_readonly` | None | Plugin version, active library alias and generation |
| `list_libraries_readonly` | None | Configured aliases, labels, availability and policy flags |
| `search_books_readonly` | `query`, `limit`, `library`, `cursor` | Bounded metadata rows with an opaque continuation cursor |
| `get_book_metadata_readonly` | `book_id`, `library` | Metadata for one library-scoped book ID |
| `get_book_formats_readonly` | `book_id`, `library` | Path-free format sizes, modification times and availability |
| `inspect_book_format_readonly` | `book_id`, `format`, `library`, `include_text_sample=false` | Bounded EPUB structure and content signals; no ebook text |
| `assess_book_quality_readonly` | `book_id`, `library`, optional `formats` | Score, reasons, warnings and structured inspection errors |
| `compare_book_quality_readonly` | `left`, `right`, `policy` | Two assessments and a non-mutating retention proposal |
| `find_duplicates_readonly` | `library`, `limit`, `target_limit`, `cursor` | One bounded pair-comparison segment |
| `find_cross_library_duplicates_readonly` | source and target aliases, limits, optional query and cursor | One bounded cross-library comparison segment |
| `content_server_status_readonly` | None | Authenticated content-server URL when it can be stated unambiguously |
| `list_scheduled_news_readonly` | None | Enabled or bridge-disabled recipe state, schedule, retained prior schedule, last download and customisation metadata |
| `list_native_tasks_readonly` | `limit`, `offset`, optional `status`, `query` | Native GUI tasks, pagination and persistence status |
| `get_native_task_readonly` | `task_id` | One retained native task's metadata and status |
| `get_native_task_log_readonly` | `task_id`, `offset`, `limit` | Redacted log page with character-based continuation |
| `list_bridge_jobs_readonly` | None | Bridge audit and job records |
| `get_bridge_job_status_readonly` | `job_id` | One bridge audit or job record |

EPUB inspection accepts files up to 64 MiB and archives with at most 4,096 entries or 256 MiB of expanded data. It scans no more than 8 MiB of content and runs for at most five seconds. Assessment and comparison convert supported inspection failures into `grade: unknown` results with `inspection_errors`; a direct inspection call returns the corresponding stable error.

Duplicate searches are segmented. Pass `next_cursor` back unchanged with the same arguments until it becomes `null`.

Native task history retains up to 30 days, 2,000 records and 32 KiB of log text per task. Redacted records persist in Calibre's configuration directory. A completed task does not establish SMTP acceptance or Kindle delivery. See [native task history](docs/native-task-history.md) for capture, privacy and validation details.

## Mutation gate

`capabilities_mutation()` and all mutation tools appear only when every condition in this table holds:

| Condition | Required state |
|---|---|
| Calibre runtime | Exactly 9.15.0 |
| UI token | Saved in the plugin configuration |
| Mutation setting | **Enable implemented mutation tools** checked in the plugin UI |
| Environment override | `CALIBRE_UMCP_BRIDGE_TOKEN`, when set, matches the saved UI token |

An environment-only token can authenticate HTTP requests. It cannot enable mutations. A mismatched environment override hides the mutation surface.

Metadata, format, cover, recipe-schedule, import, deletion, merge, conversion, copy, move, export and e-mail mutations accept `expected_active_library` and `expected_active_generation`. The bridge checks both before changing Calibre. Library switching requires both guards.

### Mutation tools

| Tool | Main inputs | Operation |
|---|---|---|
| `capabilities_mutation` | None | Mutation policy, stable errors and a compact tool index |
| `update_book_metadata_mutation` | `book_id`, `changes` | Updates validated standard or custom metadata with rollback |
| `begin_import_attachment_mutation` | filename, byte count, SHA-256, optional format | Opens a bounded staged upload |
| `append_import_attachment_mutation` | `upload_handle`, base64 chunk | Appends one bounded chunk |
| `finalize_import_attachment_mutation` | `upload_handle` | Verifies size and SHA-256, then returns a one-time staged handle |
| `stage_import_attachment_mutation` | filename, base64 content, optional format | One-call staging for small attachments |
| `add_book_format_mutation` | `book_id`, configured path or staged handle, format, `replace` | Adds or replaces one format |
| `delete_book_format_mutation` | `book_id`, format, `allow_last_format` | Removes one format; final-format deletion needs explicit permission |
| `set_book_cover_mutation` | `book_id`, configured path or `remove=true` | Replaces or removes a cover with rollback |
| `add_book_mutation` | configured path or staged handle, format, duplicate policy | Queues a native Calibre book import |
| `download_scheduled_news_mutation` | recipe `urn` | Queues an existing recipe through `FetchNewsAction` and Calibre's scheduler |
| `update_scheduled_news_schedule_mutation` | `urn`, `days_of_week`, `hour`, `minute` | Changes an existing weekly schedule through `RecipeModel.schedule_recipe()` |
| `disable_scheduled_news_mutation` | recipe `urn` | Disables future recurrence through `RecipeModel.un_schedule_recipe()` while retaining resume metadata |
| `delete_books_mutation` | IDs, dry-run flag, confirmation | Previews, then moves confirmed books to Calibre trash |
| `merge_duplicates_mutation` | survivor ID, source IDs, confirmation, cover options | Adds missing formats and merges metadata while retaining source records |
| `convert_book_mutation` | book ID, output format, options, result/export policy | Queues a native Calibre conversion job |
| `copy_books_to_library_mutation` | IDs, destination alias, duplicate policy, optional destination map, optional `request_id` | Copies books and verifies destination hashes |
| `move_books_to_library_mutation` | copy inputs plus dry-run, confirmation and optional `request_id` | Verifies the copy and rechecks the source before moving source books to Calibre trash |
| `save_book_to_disk_mutation` | book ID, configured destination, options, overwrite flag | Queues Calibre's save-to-disk engine |
| `email_book_mutation` | book ID, configured recipient, existing format | Submits the format through Calibre's configured mail path |
| `cancel_bridge_job_mutation` | `job_id` | Requests cancellation at the next boundary supported by the native job |
| `switch_library_mutation` | alias, active-library guards, exact confirmation | Switches the visible GUI library with repair disabled |

Metadata changes support `title`, `authors`, `series`, `series_index`, `tags`, `identifiers`, `publisher`, `language`, `languages`, `comments`, `rating`, `pubdate`, `timestamp` and custom columns through `custom` or `#column_name`.

Conversion options are limited to `base_font_size`, `font_size_mapping`, `line_height`, the four margin fields, `output_profile`, `input_encoding`, `remove_paragraph_spacing`, `insert_blank_line`, `chapter`, `chapter_mark`, `page_breaks_before` and `pretty_print`.

Save-to-disk options are limited to `template`, `formats`, `save_cover`, `write_opf`, `save_extra_files`, `update_metadata`, `asciiize`, `to_lowercase`, `replace_whitespace` and `single_dir`.

## Controls and limits

| Area | Behaviour |
|---|---|
| Import paths | Book, format and cover files must be below a UI-configured import root |
| Attachment staging | Opt-in root; 1 KiB to 1 GiB files; 60-second to 24-hour expiry; 8 MiB decoded chunks; SHA-256 verification; one-time handles |
| Export paths | Save and conversion exports must stay below a UI-configured export root |
| Library aliases | Must match `^[a-z][a-z0-9_-]{0,63}$`; paths are omitted from MCP results |
| Copy and move | Destinations use configured aliases marked as copy targets; one bridge copy/move blocks other bridge mutations; a move trashes unchanged sources after verified copying |
| Request receipts | Optional copy/move `request_id`; owner-only `calibre-umcp-requests.sqlite` in Calibre's configuration directory; records are not expired automatically |
| GUI dispatch | Bridge calls wait 10 seconds for the Qt thread; `GUI_DISPATCH_PENDING` means the call may still run |
| Duplicate policies | `reject`, `skip`, `add`, `merge_missing` or `replace`; merge policies require explicit destination IDs |
| Scheduled news | Only registered `builtin:` or `custom:` URNs; one active job per URN; schedule days use Monday `0` through Sunday `6`; disabling preserves the prior schedule and last-download marker in plugin preferences without changing the recipe, its customisation or library records |
| E-mail | Recipient and format must already exist in Calibre's mail configuration; automatic conversion is unsupported |
| Content server | Returns a URL only for a running authenticated server with a concrete or explicitly advertised host |
| Short mutations | GUI-thread database calls cannot be interrupted after they start |
| Long operations | Use Calibre jobs; audit records report partial work and delayed cancellation |
| Deletion | Permanent deletion is unsupported; book removal uses Calibre trash |
| Audit | Optional redacted JSONL file plus 10 to 10,000 in-memory records; default 500 |

`update_scheduled_news_schedule_mutation()` reads the existing schedule, calls Calibre's live recipe model, checks the stored result and verifies that recipe identity, title, last-download marker and customisation fields did not change. It restores the previous schedule if the update or verification fails.

`disable_scheduled_news_mutation()` calls Calibre's live `RecipeModel.un_schedule_recipe()` on the GUI thread. It refuses a queued or running recipe, verifies that the recipe remains registered and unscheduled, and persists its prior schedule and last-download marker in the plugin preferences. Repeating the request for a known disabled recipe returns `changed=false`; an unknown recipe returns `NEWS_RECIPE_UNKNOWN`. No MCP operation re-enables a recipe in this release.

`content_server_status_readonly()` withholds the URL when the server is stopped, authentication is disabled or a wildcard bind has no advertised host. Its `reason_code` states the failed condition.

Arbitrary recipients, automatic e-mail conversion, public temporary links and device actions are unsupported. The singular `copy_book` and `move_book` methods return explicit failures.

## Retrying copy and move

Use a new `request_id` for each intended copy or move. It may contain 1–128 ASCII letters, digits, `-`, `_`, `.` or `:` and must not contain secrets. A move preview and a move execution need different IDs, because their arguments differ.

After a network timeout or `GUI_DISPATCH_PENDING`, retry with the same ID, arguments and active-library guards:

| Response | Meaning | Client action |
|---|---|---|
| Original result or error | The admission has an outcome | Use its job ID, then poll `get_bridge_job_status_readonly()` |
| `REQUEST_OUTCOME_PENDING` | The admission is stored but has no outcome | Retry the same ID later, or reconcile bridge jobs and libraries |
| `REQUEST_ID_CONFLICT` | The ID was used with different arguments | Do not reuse the ID |
| `REQUEST_RECEIPT_UNAVAILABLE` | The receipt could not be stored or completed | Reconcile before deciding whether to retry |

A replay returns the original admission response, not live job status. It also replays errors; a later new attempt needs a new ID. Do not switch to a new ID because a call timed out. Calls without `request_id` remain supported, but a client must reconcile source, destination and bridge jobs before retrying them.

Admissions still pending when Calibre exits remain `REQUEST_OUTCOME_PENDING`; the bridge never replays them. No MCP tool deletes receipts.

## Build and test

The test suite uses Python's `unittest` runner:

```sh
make test
```

Ordinary development tests do not profile. Before a release, run `make prerelease-test`; it prints CPU cumulative and allocation hotspot summaries, then deletes the raw captures immediately. Build the plugin ZIP with:

```sh
make build
```

The output is `<resolved PROJECT_TMP_ROOT>/build/calibre-umcp-plugin.zip`; run `make paths` to print the resolved root. The build packages `umcp.py` and `umcp_shared.py` from `src/calibre_umcp` without copying generated files into source.

## Install the plugin

Install from a checkout:

```sh
calibre-customize -a "$PROJECT_TMP_ROOT/build/calibre-umcp-plugin.zip"
```

linuxserver/calibre runs its profile as `abc`, so container installs normally use:

```sh
s6-setuidgid abc calibre-customize -a "$PROJECT_TMP_ROOT/build/calibre-umcp-plugin.zip"
```

The [v0.3.6 release](https://github.com/rcarmo/python-umcp-calibre/releases/tag/v0.3.6) includes a ZIP built from the same files. Its SHA-256 is `e748856ff217c84b2af53fe1a66d123e3a43eded12ef3d45d4b48c84e6794bd7`.

Restart Calibre after replacing the ZIP. The plugin starts MCP about one second after initialisation, once the active library is available. The **µMCP Bridge** menu has Status, Configure, Stop and Start commands if automatic startup fails.

### Upgrade to 0.3.6

1. Stop clients that submit library mutations. Wait for bridge copy, move, import, conversion and e-mail jobs to finish or reconcile them.
2. Back up the existing plugin ZIP and plugin settings. A library backup is a separate decision.
3. Install the new ZIP as the Calibre profile owner, then restart Calibre.
4. Check `GET /health` for plugin `0.3.6`, schema `2` and toolset `11`.
5. Reconnect MCP clients and refresh `tools/list`; copy and move should list `request_id`.

The bridge creates `calibre-umcp-requests.sqlite` beside `calibre-umcp-task-history.sqlite` and requires the Calibre user to own it with mode `0600`. It refuses symlinks, hard links, foreign ownership and group or world permission bits. Some network or Btrfs-backed configuration directories ignore the requested mode. If MCP does not start because this new file is too permissive, stop Calibre, confirm the owner and run `chmod 600` on that file only. Do not relax the check or change the directory recursively.

## Configure network access

Loopback is the default:

```sh
CALIBRE_UMCP_BRIDGE_HOST=127.0.0.1
CALIBRE_UMCP_PORT=9000
```

A container or LAN bind needs a token:

```sh
CALIBRE_UMCP_BRIDGE_HOST=0.0.0.0
CALIBRE_UMCP_PORT=9000
CALIBRE_UMCP_BRIDGE_TOKEN=<long-random-token>
```

| Variable | Default | Effect |
|---|---|---|
| `CALIBRE_UMCP_BRIDGE_HOST` | `127.0.0.1` | MCP bind address; non-loopback binds require a token |
| `CALIBRE_UMCP_PORT` | `9000` | MCP HTTP port |
| `CALIBRE_UMCP_BRIDGE_TOKEN` | Unset | Authenticates `/mcp`; must match the UI token to expose mutations |
| `CALIBRE_UMCP_CONTENT_SERVER_ADVERTISED_HOST` | Unset | Concrete host returned for an authenticated content server bound to a wildcard address |
| `CALIBRE_UMCP_AUDIT_PATH` | Unset | Redacted JSONL audit file |

Clients send `Authorization: Bearer <token>` to `/mcp` whenever a token is configured, including loopback connections. `/health` stays unauthenticated. Configure import roots, staging, export roots, library aliases, copy destinations, switching and mutation discovery in the plugin UI.

## Compatibility server

The `calibre-umcp` command, equivalent to `python -m calibre_umcp.server`, runs the read-only compatibility server. It uses stdio without transport flags. `--http --port N` publishes Streamable HTTP at `/mcp`.

The supplied `Dockerfile` and `docker-compose.yml` build this compatibility server. They do not install the Interface Action plugin or expose its mutation tools.

Legacy mutator names such as `convert_book`, `copy_book`, `move_book_destructive` and `email_book` fail with directions to the corresponding plugin tool.

## Design notes

| Document | Subject |
|---|---|
| [Architecture](docs/architecture.md) | Process and trust boundaries |
| [Design](docs/design.md) | Implementation choices |
| [Multiple libraries](docs/multiple-libraries.md) | Alias discovery, brokered reads, switching and duplicate checks |
| [Calibre 9.15 API map](docs/calibre-9.15-api-map.md) | Audited read and mutation APIs |
| [Copy/move contention and retries](docs/contention-prevention-20261205.md) | 0.3.6 handle changes, request receipts, tests and limits |
| [Native task history](docs/native-task-history.md) | Captured Calibre jobs, redaction and retention |
| [Plugin README](plugins/README.md) | ZIP contents and container installation |

The project is released under the [MIT licence](LICENSE).
