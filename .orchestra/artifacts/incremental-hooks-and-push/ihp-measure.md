# Live-store timings for the phase Outcome

Three samples per case on a consistent copy of the live SQLite store with 35,669 records. The source connection used SQLite's read-only online backup API because the build job prohibits running the store CLI. The benchmark cloned the snapshot again before opening a project or writing benchmark records.

| Requirement | Case | Samples (s) | Median (s) | Target result |
|---|---|---|---:|---|
| R1 | Hook stop handler after one valid write (excludes CLI dispatch) | 0.465, 0.415, 0.465 | 0.465 | **Failed** the 0.100 s ceiling in every sample. |
| R3 | Full validation and successful record count | 6.677, 6.626, 7.930 | 6.677 | **Passed** the 12 s ceiling in every sample. Record 6.677 s as the final target. All samples returned zero errors. |
| R4 | Store commit to updated SSE token | 1.356, 1.330, 1.210 | 1.330 | The connected stream delivered the expected token in every sample. R4 sets no numerical latency threshold. |

R1 times the production stop handler in a fresh Python process, including interpreter startup. It does not time the full `hook-stop` process, because the job restriction excluded the outer CLI dispatcher. The CLI dispatch adds to these times, so they are a lower bound on the `hook-stop` process wall time. The full-process time is not recorded here. The handler alone exceeded the ceiling. Baseline creation was outside the timed process. R3 includes Python startup, the production full-validation API, and the record count produced on successful CLI validation. R4 starts immediately after the write returns and ends when the server emits the updated SSE response body on the existing ASGI connection.

```sh
python -m scripts.benchmark_cli run --snapshot snapshot.db --output report.json --repeat 3 --timeout 45
```
