- `ccx ask --model M [--effort E]` pins the model of a quick second opinion (#1324), with the same meaning as
  `ccx run --model`: `--to auto` takes the agent that owns the model, `--effort` is used only together with
  `--model` (alone it prints the same note as `run` and is ignored), and a model outside `security.allowed_models` is
  refused before anything starts. `ask` stays read-only, low effort by default, no escalation. Without the options
  nothing changes. Docs: [install](docs/install.md).
