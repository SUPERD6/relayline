- `ccx ask --model M [--effort E]` names the model of a quick second opinion (#1324), with the same meaning as
  `ccx run --model`: `--to auto` takes the agent that owns the model, `--effort` is used only together with
  `--model` (alone it prints the same note as `run` and is ignored), and a model outside `security.allowed_models` is
  refused before anything starts. Like `run --model` it is not a hard pin: ccx may swap a model the account cannot use (always within `security.allowed_models`). `ask` stays read-only, low effort by default, no escalation. Without the options
  nothing changes. Docs: [install](docs/install.md).
