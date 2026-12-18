- `ccx ask --no-fallback` pins an ask hard (#1329): when the account cannot use the model, or the agent's quota is
  used up, the ask stops with an error (exit 2) instead of swapping the model or handing the question to the other
  vendor. It works with or without `--model` (without it, the agent's default T2 model is the one pinned). Note it is
  stronger than `ccx run --no-fallback`, which only closes the quota hand-off to the other vendor: for `ask` it also
  switches off the model swap, the way a pinned pipeline stage does. Without the option nothing changes. Docs:
  [install](docs/install.md), [advanced](docs/advanced.md).
