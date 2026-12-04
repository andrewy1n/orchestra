## Analyze

After the closing verification is `done` and before the reviewer, run:

```bash
orchestra analyze {phase} --stage close
```

| Exit code of `orchestra analyze` | Action |
| --- | --- |
| 1 | Refuse to start the reviewer. Fix each error finding first, then run it again. |
| other | Refuse to start the reviewer. Stop and ask. |
