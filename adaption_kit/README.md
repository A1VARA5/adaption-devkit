# adaption-kit

A command line tool for [Adaption](https://docs.adaptionlabs.ai/) that shows the price first, starts a paid job once, and still knows about it tomorrow. Community project, not connected to Adaption Labs.

Install and commands: [README on GitHub](https://github.com/A1VARA5/adaption-devkit).

## From Python

```python
from adaption_kit import lint_dataset

report = lint_dataset("data.csv", prompt="question", completion="answer", test="test.csv")
if report.status == "FAIL":
    raise SystemExit(report.summary())
```

`adaption_kit.run` has `estimate`, `pilot`, `run_full`, `wait_for_result` and `download`. They don't ask before spending. `pilot` and `run_full` start paid jobs, so print the `estimate` first. The commands do that for you.
