# M4 RCA on RCAEval @ `c29db6c`

Generated 2026-12-15T11:59:20+0000, wall clock 156.9 s. Service localisation only; expected AC@k with random tie-breaking. Random = all candidates tied.

## RE1-OB (125 cases)

| method | n | AC@1 | AC@3 | Avg@5 | evidence refs | invalid |
|---|---|---|---|---|---|---|
| metrics | 125 | 0.216 | 0.816 | 0.683 | 125 | 0 |
| random | 125 | 0.075 | 0.224 | 0.224 | 0 | 0 |

Excluding the 2 cases inspected during development:

| method | n | AC@1 | AC@3 | Avg@5 |
|---|---|---|---|---|
| metrics | 123 | 0.220 | 0.813 | 0.681 |
| random | 123 | 0.075 | 0.225 | 0.225 |

AC@1 by fault type:

```
{
 "cpu": {
  "metrics": 0.12,
  "random": 0.072,
  "n": 25
 },
 "delay": {
  "metrics": 0.24,
  "random": 0.077,
  "n": 25
 },
 "disk": {
  "metrics": 0.36,
  "random": 0.077,
  "n": 25
 },
 "loss": {
  "metrics": 0.04,
  "random": 0.077,
  "n": 25
 },
 "mem": {
  "metrics": 0.32,
  "random": 0.071,
  "n": 25
 }
}
```

## RE3-OB (30 cases)

| method | n | AC@1 | AC@3 | Avg@5 | evidence refs | invalid |
|---|---|---|---|---|---|---|
| logs | 30 | 0.133 | 0.933 | 0.761 | 84 | 0 |
| most_error_logs | 30 | 0.000 | 0.807 | 0.662 | 0 | 0 |
| traces | 30 | 0.583 | 1.000 | 0.917 | 62 | 0 |
| traces_no_callee | 30 | 0.000 | 0.131 | 0.156 | 90 | 0 |
| most_error_spans | 30 | 0.000 | 0.091 | 0.131 | 0 | 0 |
| traces+logs | 30 | 0.933 | 1.000 | 0.977 | 158 | 0 |
| random | 30 | 0.091 | 0.273 | 0.273 | 0 | 0 |

Excluding the 2 cases inspected during development:

| method | n | AC@1 | AC@3 | Avg@5 |
|---|---|---|---|---|
| logs | 28 | 0.143 | 0.929 | 0.758 |
| most_error_logs | 28 | 0.000 | 0.794 | 0.652 |
| traces | 28 | 0.571 | 1.000 | 0.914 |
| traces_no_callee | 28 | 0.000 | 0.126 | 0.153 |
| most_error_spans | 28 | 0.000 | 0.090 | 0.130 |
| traces+logs | 28 | 0.929 | 1.000 | 0.975 |
| random | 28 | 0.091 | 0.273 | 0.273 |

AC@1 by fault type:

```
{
 "f1": {
  "logs": 0.444,
  "most_error_logs": 0.0,
  "traces": 0.722,
  "traces_no_callee": 0.0,
  "most_error_spans": 0.0,
  "traces+logs": 1.0,
  "random": 0.091,
  "n": 9
 },
 "f2": {
  "logs": 0.0,
  "most_error_logs": 0.0,
  "traces": 0.667,
  "traces_no_callee": 0.0,
  "most_error_spans": 0.0,
  "traces+logs": 1.0,
  "random": 0.091,
  "n": 3
 },
 "f3": {
  "logs": 0.0,
  "most_error_logs": 0.0,
  "traces": 0.583,
  "traces_no_callee": 0.0,
  "most_error_spans": 0.0,
  "traces+logs": 1.0,
  "random": 0.091,
  "n": 6
 },
 "f4": {
  "logs": 0.0,
  "most_error_logs": 0.0,
  "traces": 0.5,
  "traces_no_callee": 0.0,
  "most_error_spans": 0.0,
  "traces+logs": 0.667,
  "random": 0.091,
  "n": 6
 },
 "f5": {
  "logs": 0.0,
  "most_error_logs": 0.0,
  "traces": 0.417,
  "traces_no_callee": 0.0,
  "most_error_spans": 0.0,
  "traces+logs": 1.0,
  "random": 0.091,
  "n": 6
 }
}
```

## RE3-SS (30 cases)

| method | n | AC@1 | AC@3 | Avg@5 | evidence refs | invalid |
|---|---|---|---|---|---|---|
| logs | 30 | 0.967 | 1.000 | 0.987 | 88 | 0 |
| most_error_logs | 30 | 0.000 | 0.867 | 0.713 | 0 | 0 |
| random | 30 | 0.087 | 0.262 | 0.262 | 0 | 0 |

Excluding the 2 cases inspected during development:

| method | n | AC@1 | AC@3 | Avg@5 |
|---|---|---|---|---|
| logs | 28 | 0.964 | 1.000 | 0.986 |
| most_error_logs | 28 | 0.000 | 0.857 | 0.707 |
| random | 28 | 0.088 | 0.264 | 0.264 |

AC@1 by fault type:

```
{
 "f1": {
  "logs": 1.0,
  "most_error_logs": 0.0,
  "random": 0.087,
  "n": 10
 },
 "f2": {
  "logs": 0.667,
  "most_error_logs": 0.0,
  "random": 0.088,
  "n": 3
 },
 "f3": {
  "logs": 1.0,
  "most_error_logs": 0.0,
  "random": 0.088,
  "n": 10
 },
 "f4": {
  "logs": 1.0,
  "most_error_logs": 0.0,
  "random": 0.088,
  "n": 7
 }
}
```
