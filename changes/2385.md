- `ccx ui` opens the chat page: one box to say what you want done, and one screen of who is doing what. The overview that it opened
  before is behind the *Overview* button there and has a command of its own, `ccx ui --overview`. `--days`, `--export` and `--demo` are
  about the overview and work as before, as do `--workbench`, `--changes` and `ccx demo`; `--window` and `--icon` no longer need `--chat`.
  With `ui.agent_friendly` on, `ccx ui` goes on opening the overview.
- The chat page asks first instead of taking these wrongly: a job divided between AIs (it goes out part by part), "only
  Claude" (no other is used), a time to start, "go on with yesterday's job" (it lists the ones that can), and deleting the whole project.
- The test command of a project: a compose override file that is new, `Dockerfile-test`, `Containerfile` and a file that `NODE_OPTIONS`
  names without its ending now ask again when they change.
