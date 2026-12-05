# community-bridge-mcp

A headless MCP server for a fictional nonprofit. Case workers submit emergency-assistance requests, program managers approve or reject them, and finance staff record simulated payments against fixed grant funds. Fund balances use exact cent arithmetic, approvals are atomic, retries are safe, permissions are role-based, and each nonprofit is isolated from the other.

- **Specification:** [docs/superpowers/specs/2026-12-05-community-bridge-mcp-design.md](docs/superpowers/specs/2026-12-05-community-bridge-mcp-design.md). v1.0 was written before any code. v1.1 records the changes and the reasons for them (§13).
- **Implementation plan:** [docs/superpowers/plans/2026-12-05-community-bridge-mcp.md](docs/superpowers/plans/2026-12-05-community-bridge-mcp.md)

## Setup and commands

You need Python 3.12 and [uv](https://docs.astral.sh/uv/). The runtime dependencies are pinned in `pyproject.toml` (`mcp==2.3.0`, `pydantic==2.14.4`), and everything else is locked in `uv.lock`.

```bash
uv sync                                   # install pinned dependencies
uv run community-bridge reset             # drop + recreate DB with seed data (separate from startup)
uv run community-bridge serve             # MCP server over stdio (needs COMMUNITY_BRIDGE_STAFF_ID)
uv run community-bridge demo 2>/dev/null  # scripted MCP client: discover → create → approve → pay → summary
uv run pytest -v                          # 153 tests, incl. stdio end-to-end
uv run ruff check .
```

| Env var | Purpose | Default |
|---|---|---|
| `COMMUNITY_BRIDGE_STAFF_ID` | trusted caller identity (set by the launcher, never by tool args) | *(unset → every call `UNAUTHENTICATED`)* |
| `COMMUNITY_BRIDGE_DB` | SQLite file | `./data/community_bridge.db` |
| `COMMUNITY_BRIDGE_LOG_LEVEL` | stderr log level (stdout carries only MCP frames) | `INFO` |

`serve` exits with code 2 if the database doesn't exist, and tells you to run `reset`. It never seeds the database on startup.

**MCP client configuration** (Claude Desktop style, one entry per identity):

```json
{
  "mcpServers": {
    "community-bridge-manager": {
      "command": "uv",
      "args": ["--directory", "/path/to/community-bridge-mcp", "run", "community-bridge", "serve"],
      "env": { "COMMUNITY_BRIDGE_STAFF_ID": "cb_manager",
               "COMMUNITY_BRIDGE_DB": "/path/to/community-bridge-mcp/data/community_bridge.db" }
    }
  }
}
```

**Fixture identities:**

| Nonprofit | Case worker | Program manager | Finance |
|---|---|---|---|
| Community Bridge (`np_cb`) | `cb_case_worker` | `cb_manager`, `cb_manager_2` | `cb_finance` |
| Harbor Relief Network (`np_hr`) | `hr_case_worker` | `hr_manager` | `hr_finance` |

The seed funds are `fund_cb_esg` ($10,000), `fund_cb_small` ($500), `fund_hr_general` ($5,000) and `fund_hr_utility` ($2,000). Each nonprofit has three participants; one of them is `par_cb_ana`.

**Demo output** (actual run):
```
[cb_case_worker] discovered 10 tools: approve_request, create_request, get_funding_summary, get_request, list_funds, list_participants, list_requests, record_payment, reject_request, whoami
[cb_case_worker] create_request  -> req_18c9… Pending  $300.00
[cb_manager]     approve_request -> Approved  available $9700.00
[cb_finance]     record_payment  -> Paid      paid $300.00
Final fund_cb_esg: allocation 10000.00 | committed 0.00 | paid 300.00 | available 9700.00
```
The demo starts one server subprocess per identity, all on the same database. That is the real trust model: whoever launches the process sets the identity. Running it a second time doesn't change any balances, because the request is created with `client_request_id="demo-001"` and repeat approve and pay calls are idempotent.

## How it works

`server.py` holds the thin MCP tools. They call `services.py`, which holds every business rule and permission check in the spec's check order (§5.6). The services call `repository.py`, which is SQL only, and every query in it filters on `nonprofit_id`.

- **Money:** amounts arrive as strings like `"300.00"` and are parsed to integer cents with an ASCII-only regex. No floats are used anywhere.
- **Balances** are never stored. Committed is the sum of `Approved` amounts and paid is the sum of `Paid` amounts; available is the allocation minus both.
- **Retries** follow the matrix in spec §5.3. Repeating an action whose effect has already happened returns `already_applied: true` and changes nothing. A conflicting action returns `INVALID_TRANSITION`. A repeated `create_request` with the same `client_request_id` returns the original request.
- **Permissions:** the staff ID comes from the environment. It is resolved against the `staff` table on every call to get the role and nonprofit, then `authorize()` runs before any record lookup. Records that belong to another nonprofit return `NOT_FOUND`, so their existence isn't revealed. Errors come back as `isError: true` with JSON content of the form `{"error": {code, message, details?}}`.

### Competing approvals

Every mutating service runs inside `BEGIN IMMEDIATE` (`db.write_txn`), which takes SQLite's single write lock *before* the request and fund are read. The funds check and the status change therefore happen in the same locked transaction. A second approver waits on the 5-second busy timeout, then sees the first reservation. As a second guard, status updates use `WHERE status = 'Pending'` and assert that exactly one row changed. As a third, the database enforces `UNIQUE(payments.request_id)`.

**How I verified it:** [tests/test_concurrency.py](tests/test_concurrency.py) runs two threads, each with its own connection, behind a barrier. Two managers approve two $300 requests on the $500 fund at the same moment, and the funds read is slowed by 50 ms to widen the race window. The test runs 20 times and passes 20 out of 20: one approval succeeds, the other gets `INSUFFICIENT_FUNDS`, and $200 remains available. To prove the test can fail, I broke the code on purpose and then reverted it:
- With a deferred `BEGIN`, it **failed 20 times out of 20**: the second approver got `sqlite3 "database is locked"`.
- With no transaction at all, it **failed 20 times out of 20** with `['ok', 'ok']`. Both approvals went through and overspent the fund.

## Traceability (requirement → code → tests)

The code is in `src/community_bridge/`; test files are in `tests/`.

| ID | Implementation | Tests |
|---|---|---|
| FR-1 lookup | `services.list_participants`, `list_funds`; `repository.search_participants` | `test_create::test_list_participants_scoped_and_searchable`, `test_list_funds_scoped`, `test_participant_search_treats_wildcards_literally` |
| FR-2 create | `services.create_request` | `test_create::test_create_starts_pending_and_reserves_nothing` |
| FR-3 approve | `services.approve_request` | `test_lifecycle::test_happy_path_matches_brief` |
| FR-4 reject | `services.reject_request` | `test_lifecycle::test_reject_leaves_funding_unchanged` |
| FR-5 pay | `services.record_payment`; `repository.mark_paid`, `insert_payment` | `test_lifecycle::test_happy_path_matches_brief`, `test_repeat_payment_is_already_applied` |
| FR-6 retrieve | `services.get_request`, `list_requests` | `test_reads_isolation::test_get_request_any_cb_role`, `test_list_requests_filters_and_total` |
| FR-7 summary | `services.get_funding_summary`, `fund_summary` | `test_lifecycle::test_summary_totals_and_pending` |
| BR-1 transitions | `services.TRANSITIONS` | `test_lifecycle::test_invalid_transitions` |
| BR-2 balance math | `repository.fund_balances`, `services.fund_summary` | `test_lifecycle::test_happy_path_matches_brief`, `test_paid_money_stays_spent` |
| BR-3 no overspend | `services.approve_request` | `test_lifecycle::test_insufficient_funds`, `test_exact_remaining_balance_can_be_approved` |
| BR-4 atomic approval | `db.write_txn` (BEGIN IMMEDIATE) | `test_concurrency::test_competing_approvals_cannot_overspend` |
| BR-5 idempotent repeats | `services.TRANSITIONS` ("already"), `payments.request_id UNIQUE` | `test_lifecycle::test_repeat_approve_is_already_applied`, `test_approve_after_paid_is_already_applied`, `test_repeat_payment_is_already_applied`, `test_repeat_reject_is_already_applied`; `test_seed::test_payment_unique_per_request` |
| BR-6 create retry key | `services.create_request`, `UNIQUE(created_by, client_request_id)` | `test_create::test_create_replay_same_key_returns_original`, `test_create_same_key_different_content_conflicts`, `test_same_key_other_case_worker_creates_new`; `test_e2e_stdio::test_demo_rerun_is_idempotent` |
| BR-7 exact money | `money.parse_amount`, `format_cents` | `test_money::*`; `test_server::test_schema_rejects_number_amount` |
| BR-8 failures change nothing | `write_txn` rollback; validation before writes | the `snapshot()` asserts in `test_create`, `test_lifecycle`; `test_seed::test_write_txn_rolls_back_on_error` |
| SEC-1 identity | `identity.resolve_caller`, `config.staff_id_from_env`, `server._invoke` | `test_identity::test_resolve_rejects_missing_or_unknown`; `test_server::test_unknown_identity_every_tool`; `test_e2e_stdio::test_unauthenticated_over_stdio` |
| SEC-2 roles | `identity.authorize`, `PERMISSIONS` | `test_identity::test_authorize_matrix`; `test_lifecycle::test_role_restrictions`, `test_forbidden_checked_before_lookup`; `test_e2e_stdio::test_forbidden_over_stdio` |
| SEC-3 nonprofit scope | `repository.*` (`WHERE nonprofit_id`), composite FKs in `db.SCHEMA_SQL` | `test_reads_isolation::test_hr_cannot_see_cb`, `test_hr_summary_unaffected_by_cb_activity`; `test_lifecycle::test_foreign_nonprofit_cannot_act`; `test_create::test_create_unknown_or_foreign_refs_not_found`, `test_description_is_inert_data`; `test_server::test_extra_scope_arguments_are_ignored` |
| NFR-1 persistence | `db.py` (SQLite, WAL) | `test_seed::test_write_txn_commits`, `test_reset_creates_seed` |
| NFR-2 reset | `seed.reset_database`, `cli reset` | `test_seed::test_reset_wipes_existing_data`, `test_cli_reset`; `test_server::test_serve_refuses_missing_db` |
| NFR-3 stdio + stderr logs | `server.build_server`, `config.configure_logging`, `cli serve` | `test_e2e_stdio::*` (any stdout noise breaks the protocol); manual: `serve </dev/null 2>/dev/null \| wc -c` → `0` |
| NFR-4 pinned deps | `pyproject.toml`, `uv.lock` | `uv sync` |
| NFR-5 schemas, structured results | `server.py` (`Annotated[CallToolResult, Model]`), `models.py` | `test_server::test_lists_ten_tools_with_schemas`, `test_success_result_is_structured`, `test_error_result_shape`, `test_unexpected_error_is_internal_without_details` |
| NFR-6 E2E + demo | `demo.run_demo`, `open_session` | `test_e2e_stdio::test_demo_flow_end_to_end` |

## Test results

The latest full run gave `uv run pytest -q` → **153 passed in 12.97s**, and `uv run ruff check .` → **All checks passed!**

Not covered by automated tests:
- **Stdout cleanliness** is checked manually. Indirectly, every stdio end-to-end test would break if anything else wrote to stdout.
- **Client configuration:** the Claude Desktop config above wasn't tried in a real desktop client.

## AI-assisted workflow

I worked with Claude Code using a spec-first workflow: brainstorm, spec, independent review of the spec, plan, then test-driven implementation.

1. **Requirements and spec.** *Prompt:* "Go through the documentation … help me understand what we are trying to build … spec driven development." Claude summarized the brief, then asked one decision at a time. I chose the retry semantics (repeats succeed with `already_applied`, plus a create retry key) and how balances are tracked (derived from request statuses). When I asked, it walked through concrete examples, such as a payment retry and a duplicate submission. A fresh-context reviewer then read the spec "as a builder who can't ask questions." It raised the time budget, plus three points Claude settled and recorded: SDK validation order, seed details, one process per identity. *Evidence:* spec §5.6 and §6 notes; the change log.
2. **Planning and coding (a correction).** Spec v1.0 said extra tool arguments would be *rejected* with `extra="forbid"`. Before writing the plan, Claude checked PyPI, found `mcp` 2.3.0 (a new major version), and ran a throwaway server and client. The run showed that FastMCP is now called `MCPServer`, that **unknown arguments are silently dropped** and can't be configured otherwise, and that `ToolError` text gets an "Error executing tool …" prefix. So we changed AC-15 to "ignored and grants nothing", and switched tools to return `Annotated[CallToolResult, Model]` so error JSON stays clean. *Evidence:* the spike output; spec v1.1 change log; `test_server::test_extra_scope_arguments_are_ignored`, `test_error_result_shape`.
3. **Debugging and verification.** For the concurrency guard, I didn't take a passing test on trust: we broke the lock on purpose, saw `database is locked` failures with a deferred transaction and `['ok','ok']` overspends with no transaction, then reverted. Separately, while reviewing the plan Claude noticed that Python's `\d` matches non-ASCII digits, so `"٣٠٠"` would have parsed as 300. The amount regex now uses `[0-9]`. *Evidence:* the commit message of `2c1b1a3`; `test_money::test_parse_amount_invalid` (`"٣٠٠"`, `"300.00\n"`).

## Time, limitations, next steps

**Actual time spent:** TODO(user): fill in.

**Known limitations:**
- One identity per server process (the stdio model). Multi-user access needs the HTTP and OAuth design in spec §11.
- The SDK checks argument types, enums and ranges before our code runs, and reports failures as `isError` with plain text rather than our `VALIDATION_ERROR` code (spec §5.6).
- SQLite allows one writer at a time, which is fine for this scale. The audit log is written but not exposed through a tool. Unknown extra arguments are ignored rather than rejected.

**Next priorities:**
1. Streamable HTTP transport, acting as an OAuth resource server (spec §11), with `sub` mapped to staff membership.
2. Map SDK schema errors to `VALIDATION_ERROR`.
3. Expose request history from `audit_events`.
4. Move to Postgres (a conditional update or `SELECT … FOR UPDATE`) if the service runs as several instances.
