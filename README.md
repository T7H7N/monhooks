<h1><picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/assets/banner.svg">
  <img src="docs/assets/banner-light.svg" alt="monhooks">
</picture></h1>

Run desktop routines and see which ones have stopped producing results.

[![MIT](https://img.shields.io/badge/license-MIT-776916?style=flat)](LICENSE) ![Python 3.9+](https://img.shields.io/badge/python-3.9%2B-776916?style=flat) ![Standard library](https://img.shields.io/badge/dependencies-stdlib-776916?style=flat) [![Tests on main](https://img.shields.io/github/actions/workflow/status/T7H7N/monhooks/tests.yml?branch=main&label=tests&style=flat)](https://github.com/T7H7N/monhooks/actions/workflows/tests.yml)

**[Get started](#quick-start)**　·　[Korean](README.ko.md)

### What it solves

Monhooks runs small desktop automation modules and compares a ledger of expected routines with the modules, scheduled jobs, and success evidence it can see.  
A routine can disappear or stop updating its success marker while the rest of the workspace keeps running.  
The ledger gives that condition a visible result.

<table>
<tr>
  <td width="33%" valign="top"><img src="docs/assets/feature-1.svg" width="30" alt=""><br><strong>Cadence</strong><br>Set a schedule and a command for each module folder.</td>
  <td width="33%" valign="top"><img src="docs/assets/feature-2.svg" width="30" alt=""><br><strong>Routine ledger</strong><br>Find missing jobs and overdue success records.</td>
  <td width="33%" valign="top"><img src="docs/assets/feature-3.svg" width="30" alt=""><br><strong>Watchdog</strong><br>Watch for a core exit or a late heartbeat.</td>
</tr>
</table>

<picture>
  <source media="(max-width: 600px)" srcset="docs/assets/workflow-compact.svg">
  <img src="docs/assets/workflow.svg" alt="Module execution, success evidence, and ledger checks">
</picture>

<picture>
  <source media="(max-width: 600px)" srcset="docs/assets/usage-compact.svg">
  <img src="docs/assets/usage.svg" alt="A ledger check reports the sample command as healthy">
</picture>

## Quick start

Run these commands from the checkout with Python 3.9 or later. On systems where Python 3 is exposed as `python3`, use that name.

```console
python -B -m monhooks --root examples modules list
python -B -m monhooks --root examples run-once
python -B -m monhooks --root examples status
python -B -m monhooks --root examples ledger check
python -B watchdog.py --root examples --help
```

The examples are `aging-file` (watch an external signal file), `free-space` (warn when the workspace volume is low), and `sample-command` (run a workspace inventory script and verify its completion line). Refresh the sample signal's modification time if it is a day old. Use a dedicated workspace for a recurring run.

## A module

Create a direct subdirectory under `modules/` and add `manifest.json`. By default `--root` is the current directory. A workspace may contain `monhooks.json` with `tick_seconds` (default 5), `modules` (default `modules`), or `ledger` (default `ledger.json`). Paths in workspace settings are relative to the workspace unless absolute.

```json
{
  "name": "sample-job",
  "cadence": {"type": "interval", "seconds": 60},
  "execution": {"type": "script", "argv": ["{python}", "existing_job.py"]},
  "timeout_seconds": 5,
  "health_max_age": 180,
  "priority": 20,
  "enabled": true,
  "notify_failure": true
}
```

Modules run serially in ascending priority (default 100), with ties resolved by name. In addition to `interval`, use `{"type":"cycle"}` or `{"type":"daily","at":"08:30"}`. Intervals measure from the last attempt's start. Daily runs use local civil time and allow one attempt per date. A module discovered or re-enabled after the scheduled minute waits until the next date. An existing module can catch up once later on the same day. A daily attempt remains recorded if the runner exits during it.

Modules can be turned on and off without a restart. For example, change `"enabled": true` to `"enabled": false` in the manifest. The next cycle rereads it and skips the module. Set it back to `true` to resume.

Three adapters can use existing automation as it is:

- **Script** runs an argument array such as `{"type":"script","argv":["{python}","existing_job.py"]}`. Put the interpreter explicitly in the array when needed.
- **Executable** runs an argument array such as `{"type":"executable","argv":["./report-tool","--daily"]}`.
- **File mirror** reads only the modification time of a file maintained by an external process. For example, use `{"type":"file_mirror","path":"signal.txt"}` with `"health_max_age": 120` in the manifest. The mirror never launches that process. Its cadence defaults to every cycle.

Commands run in their module directory. Plain program names use the program search path, explicit relative paths use the module directory, and position-zero `{python}` selects the runner's interpreter. Script arguments, mirror paths, and marker paths can point to existing files outside the module directory.

Health measures how old the last successful record is, regardless of whether a process is alive. Any module can set `health_max_age` in seconds. A mirror requires it. Beyond the limit, `status` reports `stale` and the runner sends a warning when `notify_failure` is enabled. A launched module with no success gets one health window from activation. A missing mirror is stale, and an unreadable or future-dated mirror is unknown.

Scripts and executables require exit zero and can additionally check a success marker or output. A program that always exits zero needs an independent signal that its work actually finished.

| Success type | Example | Meaning |
| --- | --- | --- |
| Exit code | `"success":{"type":"exit_code"}` | Exit zero is sufficient (default). |
| Marker file | `"success":{"type":"marker","path":"report.ok"}` | The file must appear or its modification time must advance during this invocation. |
| Output | `"success":{"type":"output","contains":"report ready"}` | This invocation's combined output must contain the case-sensitive UTF-8 bytes. |

A Python function can also run in a child process. Set `execution` to `{"type":"function","file":"job.py","callable":"run"}`. It receives a context with `name`, `started_at` (Unix seconds), `root`, `module_dir`, and `state_dir`. Return `None` for quiet completion or an object with `kind`, `message`, and an optional stable `key`.

```python
def run(context):
    return {"kind": "complete", "key": "report-ready", "message": "Report is ready."}
```

| Manifest object | Fields | Rules |
| --- | --- | --- |
| `manifest` | `name`, `cadence`, `execution`, `timeout_seconds`, `priority`, `enabled`, `notify_failure`, `health_max_age` | Use a unique lowercase name. Launched modules require a positive timeout in seconds. Mirrors require a positive health age. Both flags default to true. |
| `cadence.cycle` | `type` | Every cycle. |
| `cadence.interval` | `type`, `seconds` | Positive interval. |
| `cadence.daily` | `type`, `at` | Local time in HH:MM. |
| `execution.function` | `type`, `file`, `callable` | Python file inside the module folder. Callable defaults to `run`. |
| `execution.script` | `type`, `argv`, `success` | Required argument array. Optional success rule. |
| `execution.executable` | `type`, `argv`, `success` | Required argument array. Optional success rule. |
| `execution.file_mirror` | `type`, `path` | Required path to a regular file. Omit the launch timeout. |
| `success.exit_code` | `type` | Default for scripts and executables. |
| `success.marker` | `type`, `path` | Marker path relative to the module folder unless absolute. |
| `success.output` | `type`, `contains` | Nonempty, case-sensitive substring. |

The runner records attempts and successes in `state/runs.json`, progress in `state/heartbeat.json`, events in `logs/events.jsonl`, and child output in `logs/<name>.log`. Set `"logging":{"max_bytes":1048576,"backups":3}` in workspace settings to change rotation. Backups are numbered from `.1` (newest). Set `backups` to zero to keep just the active file. A lock covers one runner per workspace. `daemon` waits for the configured interval after each cycle.

## Ledger and evidence

Put an object with a `routines` array in `ledger.json`. Each row includes `name`, `owner`, one line of `purpose`, `kind`, `ref` (defaults to `name`), `expected_seconds`, and `evidence`. Names and kind/reference pairs must be unique. Add `grace_seconds` for tolerated delay and optionally `active_since` in Unix seconds to allow a new routine one evidence window. A paused row uses `"enabled": false` and a nonempty `reason`.

| Kind | Reference and inventory | Evidence |
| --- | --- | --- |
| `module` | Manifest name in the workspace's module folder | `{"type":"module_success"}` reads the recorded time of a `complete` result. |
| `schedule` | Windows task path or tagged current-user cron job | `{"type":"file","path":"signals/report.ok"}` reads a marker's modification time. |
| `service` | Service name. Optional `"service_inventory":"signals"` in workspace settings discovers names from files such as `signals/worker.alive`. | A file marker updated after the service's successful work. |

A `module` row can also use file evidence. Update a file marker only after the work you want to prove has succeeded. Scheduler inventory verifies presence. A scheduler entry can remain present after its job stops producing success evidence.

Set `"scheduler":{"type":"windows","folder":"\\Automation"}` in workspace settings to include the selected task folder and its descendants visible to the current account. Windows uses `schtasks` and can fall back to a folder query through Windows PowerShell when the full listing fails. Set `"scheduler":{"type":"cron"}` for the current user's crontab and place a line such as `# monhooks: example-job` just before each managed cron job. Its ledger reference is `example-job`.

### Add an inventory adapter

For a JSON list of hooks or commands, choose the path, list location, and field names in workspace settings:

```json
{
  "inventory_adapters": {
    "workspace-commands": {
      "type": "json_hooks",
      "path": "commands.json",
      "list_path": ["automation", "hooks"],
      "fields": {"event": "on", "condition": "filter", "target": "command"}
    }
  }
}
```

If `commands.json` contains `{"automation":{"hooks":[{"on":"saved","filter":"images","command":"index-assets"}]}}`, add a ledger row with `"kind":"workspace-commands"` and `"ref":["saved","images","index-assets"]`. Use file evidence and the usual owner, purpose, and interval fields. Use `""` for an unconditional entry and omit `list_path` for a top-level list. Changing a condition changes the identity. Inventory entries are read as data. They are never launched by the ledger.

Python callers can also supply adapters to `ledger.check`. Implement an inventory reader and a reference normalizer, then register them by type. For example, `adapters={"catalog": InventoryAdapter(read_catalog, str)}` pairs with `"inventory_adapters":{"assets":{"type":"catalog"}}`. The reader takes the workspace path and source settings and returns `Inventory(items, error)`; import both types from `monhooks.inventory`. The item mapping uses normalized references as keys and display names as values.

### Exclusions and startup grace

Use a ledger-level `exclusions` array for deliberately ignored names. For example, `"exclusions":[{"kind":"schedule","pattern":"\\Automation\\Generated-*","reason":"The scheduler recreates these names"}]`. The pattern matches the normalized reference and the reason is required and reported. Windows task patterns are case-insensitive. Three-part references are matched against their compact JSON form.

`ledger check` reports `healthy`, `pending`, `overdue`, `unregistered`, `missing`, `inactive`, `unknown`, `disabled`, or `excluded`. An absent reference in a readable inventory is `missing`; an unreadable inventory can make it `unknown`. An otherwise overdue row is `pending` during the 900-second startup window after boot or a detectable interactive Windows logon. If boot time is unavailable, that row is `unknown`. Set `boot_grace_seconds` in workspace settings to change the window or set it to zero to disable it.

`status` and `ledger check` print reports. Schedule the ledger command separately for periodic reports. Its exit code is 1 for an adverse or unknown finding or an inventory error. `run-once` returns 1 for a discovery, execution, mirror, or delivery error. Argument errors return 2.

## Notifications

Set the `notifier` object in `monhooks.json`.

- `{"type":"file","path":"logs/notifications.jsonl","cooldown_minutes":10}` appends one JSON object per delivered event.
- `{"type":"command","argv":["send-notice","desktop"],"timeout_seconds":10,"cooldown_minutes":10}` adds the JSON event as one final argument. The program runs in the workspace and exit zero acknowledges delivery.
- `{"type":"noop"}` is a sink for trials and the default.

The event kinds are `complete`, `warning`, `failure`, and `decision`. A quiet completion only updates records. A message on a completion is forwarded, and `notify_failure` controls failure, timeout, and stale warnings. If two or more modules with alerts enabled time out in one cycle, a single `host saturated?` warning names them.

The cooldown suppresses a repeated module, kind, and key already sent or queued. By default, each producer sends up to three warnings or failures per 600-second window, then counts additional distinct events. The next cycle after the window closes delivers a `burst-summary` with the count, even during a quiet cycle. An unsuccessful summary stays queued for retry. Set `burst_limit` and `burst_window_seconds` in the notifier settings to adjust the window. A limit of zero disables grouping. The core and the watchdog use the same configured adapter and event format. Each keeps its own window.

## Watchdog and scheduling

From the checkout, run `python -B watchdog.py --root examples` to supervise a daemon. Interrupt the watchdog for an orderly shutdown. Use one watchdog per workspace. Keep the stale threshold greater than the daemon interval.

On Windows, run `pythonw -B watchdog.py --root examples` for a windowless launch. For logon startup, use Windows Task Scheduler with `pythonw.exe` as the program and the checkout as **Start in**. The task can also be marked **Hidden**. These launch paths avoid a dependency on a separate script host.

```text
Program: pythonw.exe
Arguments: -B watchdog.py --root examples
Trigger: At log on
```

For the current user's cron, define `MONHOOKS_CHECKOUT` in the crontab with the checkout directory and add this entry.

```cron
# monhooks: monhooks-daemon
@reboot cd "$MONHOOKS_CHECKOUT" && exec python3 -B watchdog.py --root examples
```

## Design notes

- Several low-priority modules can time out together when other work consumes the host CPU.  
  Workspace `"priority":"below_normal"` lowers the core and its children and is off by default. A combined timeout warning names the affected modules. Check which work is using the CPU before treating those timeouts as module faults.
- Descendants can keep consuming resources after their monitor exits.  
  Windows assigns commands to a kill-on-close Job Object before release. On POSIX, a guardian cleans up the command's process group when the core connection closes. A containment setup failure adds one log entry per affected cycle and shows `isolation.mode: none` in `status`.
- A windowless monitor can still open a console when it launches console commands.  
  Its Windows child launches request no console window.
- A vanished module can escape detection if it is removed from the comparison baseline.  
  The runner retains the previously active module and warns if it remains absent or broken on the cycle after grace.
- A fresh heartbeat file can outlive the core that wrote it.  
  The independent watchdog checks the child it launched and accepts heartbeats tied to that launch. Startup and restart delays are separate from an in-progress command's bounded heartbeat allowance.
- An automation job may have no timely record just after startup.  
  Ledger boot and detectable Windows logon grace keep that result pending during the configured window. An unverified boot time keeps the result unknown.
- Generated task names change and a hook condition edit can leave two apparent entries.  
  The ledger accepts reasoned name patterns and compares hooks by their complete event, condition, and target.
- A file reader can temporarily block an atomic state update.  
  The core retries the update, logs a skipped write after repeated denials, and keeps running.

## Limits

- Modules and notification commands execute with the current account's permissions. POSIX descendants that create their own sessions can escape process-group cleanup. Watchdog restart remains independent of its best-effort notification delivery. Its own restart requires a scheduler or process manager.
- Child output uses temporary disk space until the command exits. A core journal entry can exceed the rotation size if the entry itself is larger than that size. The watchdog journal and its redirected core stream, plus file-adapter deliveries, are separate logs that the operator manages.
- Timing follows the host clock and operating availability. Slow modules extend a cycle. Local-time changes can shift when a daily slot is observed.
- Scheduler accounts and configured inventory scopes determine visibility. External services without an inventory directory are evaluated by evidence alone. The ledger checks file freshness and records, so evidence should reflect the real outcome.
- Replacing the running package is an operator deployment task. The runner has no code update mechanism.

## Compatibility

- **Built with.** Derived from a tool written and used in Claude Code.
- **Independent of the agent tool.** The runner, CLI, adapters, and watchdog use standard-library Python and operate on local configuration and files. The workflow targets Windows and Linux with Python 3.9 through 3.13.
- **Agent integration.** Agent-specific hooks and adapters are outside the package.

## Related work

OpenClaw includes a cron scheduler for issuing agent jobs at configured times. Monhooks combines local command and function execution with a ledger that compares expected routines against discoverable jobs and their success evidence. [OpenClaw scheduler](https://github.com/openclaw/openclaw/blob/611f8865206947dd30706071e987fb835e37ead9/docs/automation/cron-jobs.md)

A file-condition subscription tool is one example of automation that can be wrapped as a module. [wakesub](https://github.com/T7H7N/wakesub)

## Feedback

Tried it? Share what worked and what got in the way in [Discussions](https://github.com/T7H7N/monhooks/discussions). Use [Issues](https://github.com/T7H7N/monhooks/issues) for bugs.
