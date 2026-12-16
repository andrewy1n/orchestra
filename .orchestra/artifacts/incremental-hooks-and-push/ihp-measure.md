# Live-store timings for the phase Outcome

Fifteen samples per case on a copy of the live SQLite store with 36,023 records. The copy comes from SQLite's online backup API, and the benchmark clones it again and migrates the clone before it opens a project or writes a benchmark record. Head `d860e25a6`, clean tree, 24 CPUs. The load average was 2.38 before the run and 1.52 after it. Other deliveries share this machine, and a loaded machine gives slower numbers (see the last section).

| Requirement | Case | Median (s) | Min (s) | Max (s) | Target result |
|---|---|---:|---:|---:|---|
| R1 | Warm `hook-stop`, full process | 0.064 | 0.062 | 0.071 | **Passed** the 0.100 s ceiling in every sample. |
| R1 | Cold `hook-stop`, no server running | 0.144 | 0.141 | 0.165 | Known, documented number. The 0.100 s target covers warm stops only. |
| R3 | Full validation and successful record count | 6.554 | 6.177 | 7.884 | **Passed** the 8 s goal in every sample. All samples returned zero errors. |
| R4 | Store commit to updated SSE token | 1.094 | 1.022 | 1.190 | The connected stream delivered the expected token in every sample. R4 sets no numerical latency threshold. |

Samples in ms for R1 warm: 66, 62, 64, 63, 64, 62, 65, 61, 65, 62, 70, 65, 62, 71, 63. Samples in ms for R1 cold: 141, 144, 142, 143, 144, 143, 143, 144, 146, 164, 145, 145, 142, 141, 151.

## What each case times

- **R1 warm** times the whole `python -m orchestra.cli hook-stop --claude` process from launch to exit, with the resident hook server already running. The benchmark starts the server in its setup, as `hook-start` does in a session. The input is one valid write after a saved session baseline. The harness blocks on the process exit and starts the clock before the process launch, so the number includes interpreter start, the client, the socket round trip and the server's incremental validation.
- **R1 cold** times the same process when no server runs. The benchmark stops the server before each sample. The client then starts a server, waits until it answers, and sends the request. This path happens when a session never ran `hook-start`, or after the server exits (one hour without a stop hook, or a code change). It is slower on purpose: there is no in-process fallback.
- **R3** times `canon validate`-equivalent full validation through the production API in a fresh Python process, including startup.
- **R4** starts when the write returns and ends when the server emits the updated SSE body on the existing ASGI connection.

```sh
python -m scripts.benchmark_cli run --snapshot snapshot.db --output report.json --repeat 15
```

## Earlier numbers and loaded runs

- The first measurement of this phase timed only the handler and gave a 0.465 s median. The current numbers replace it. Each stop in the history of this branch was measured on the same store copy: 0.466 s at the start, about 0.11 s after the SQL and import work, and 0.064 s with the resident server.
- The benchmark harness used to wait for the process with a polling timeout. `Popen.wait(timeout=...)` polls in steps of up to 50 ms, so samples carried up to 50 ms of harness delay. The harness now blocks on the exit and uses a timer for the timeout. The earlier 0.114 s figure included that delay.
- On a loaded machine (load average 9–16 from other deliveries) the same code measured warm `hook-stop` at a median of 0.068–0.090 s with a maximum of 0.097–0.132 s, cold `hook-stop` at 0.157–0.207 s, and full validation at 7.3–9.7 s. Full validation passes the 8 s goal on a quiet machine and can exceed it under heavy load.
