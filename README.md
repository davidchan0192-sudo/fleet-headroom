# Fleet Headroom 1.0.0

Portable Windows x64 tool for opt-in AI workers. Python 3.12 standard library, no service or admin. The CLI prints one JSON response. Run python -I -B headroom.py status to sample available physical bytes, commit and self-only counters. Standalone plan and apply always return NO_SAFE_ACTION because another process cannot own your worker's mapping. Unknown options cannot select a PID.

## Quick start

Run from the folder containing these files on Windows x64 with Python 3.12.

```powershell
python -I -B headroom.py status
python -I -B headroom.py plan
```

The first command reads local counters. The second demonstrates a safe refusal outside an opted-in worker. For example, an AI assistant can explain the status JSON to a local operator or suggest a plan for an idle index cache. Keep diagnostics private. Never let a model supply a grant.

## Integration

Use worker.Worker(rebuild, threshold) in a trusted, single-threaded event loop with a deterministic rebuild function returning expendable bytes and an integer RAM-used threshold from your controller. This example hashes its cached data, rebuilds on a miss, and invalidates park tickets on use. No original data belongs here. Pass only explicitly opted-in idle, resumable derivatives, never active work, model weights, or data owned by other apps. Calling idle() parks the current mapping. Each block has a 64 MiB cap. A rebuild temporarily needs both input and mapped memory. Do not opt in unless a miss is affordable.

For an AI search worker, cache a reproducible lookup table. The application supplies both arguments below. Run each step at the indicated event.

```python
from worker import Worker

cache_worker = Worker(rebuild_lookup_bytes, ram_threshold_percent)
cache_worker.work()                       # compute the example digest
cache_worker.idle()                       # park when work has ended
# The trusted loop samples pressure as described below.
plan = cache_worker.command({"op": "plan"})
```

1. Feed worker.session.sample() from the existing trusted cadence, never from a model. No internal poller, network, AI call or missing-policy default. Samples use Windows K32GetPerformanceInfo and K32GetProcessMemoryInfo. Fault counts include soft faults. Missing counters are null. Three RAM readings over at least 30 s, 10–25 s apart, must meet threshold. Invalid samples or discontinuities break streaks. After a decision require three readings at least two percentage points healthier and 60 s more sustained recovery. No CPU trigger. At apply recheck live pressure and five-second freshness.
2. The only agent input is a decoded object with one op, plan or apply. Use worker.command({"op":"plan"}). A PLAN is advisory. For apply the trusted owner calls worker.command({"op":"apply"}, incident_directory, grant) while holding its existing exclusive broker lease. Never deserialize capabilities from agent input. The synchronous bounded grant(ticket, path, used_percent) must return literal True twice for this exact parked object, owner, trusted generation, policy, fresh incident, permission, adequate commit and recovery margin, and confirmed exclusion of maintenance, other actions and protected workloads. Refuse on any unknown. Never call back into this worker from grant.
3. Supply the same existing private local C: Path per incident across restarts and callers. No links or untrusted writers. No action without this binding. Bind the broker's one durable decision to this directory, never rotate on retry. Exclusive creation and sync of headroom.intent precedes unmapping. headroom.result records success. Missing or ambiguous responses, orphan files and crashes require owner reconciliation without replay. The two leaves are incident evidence only. Local files alone cannot exclude a different controller or guarantee power-loss persistence.
4. RELEASED measures the closed anonymous mapping length. Available and commit deltas include unrelated activity. Never equate them with guaranteed machine-wide savings. Disable by withholding grants, stop routing and rebuild on a miss. Restore the prior caller, retain receipts. No autostart, system clean, process handle to other apps or deployment integration.

Run python -I -B test_headroom.py for isolated checks. python -I -B worker.py --proof runs one disposable 256 KiB worker over 30 seconds with a deliberately artificial 3% threshold and a temporary local incident. It checks a miss and a matching rebuild. Never use this lab threshold or grant on a host controller.

## Validation and limits

Version 1.0.0 was checked on Windows with Python 3.12 using isolated worker checks and a disposable mapping. This demonstrates local release and rebuild only. Your application must supply its own controller and exclusion guarantees.

## Provenance

Original MIT implementation. Conceptual reuse only. No third-party code or assets redistributed. No implied license to upstreams.

- https://github.com/IgorMundstein/WinMemoryCleaner/tree/7de268b700a9cf414feefbc9407e7f8b58120934 (3.0.9-beta.2). Adapted the optional physical RAM threshold concept to sustained samples, avoided system-wide operations. GPLv3 LICENSE.
- https://github.com/henrypp/memreduct/tree/2f5c55d15f69a2c88859e036b16c6f4c971e1968 (3.5.2). GPLv3 LICENSE. Rejected broad cache and standby operations.
- https://github.com/0xCodez/cleanly/tree/b62bef4d4478cd8d570dcdc537eaddb61ae53eeb (0.2.0). Disk cleaner, package.json marked UNLICENSED. No reuse.

