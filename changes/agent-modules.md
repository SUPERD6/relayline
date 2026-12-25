- **Another AI in one small file, no code** (experimental, everything off): an agent CLI that speaks ACP is described in
  `<hub>/modules/<name>/plugin.json` and turned on with `ccx config set modules.on "name"`, which shows what it starts, how it is billed and
  how far it was tried. It is used only when you name it; ccx never picks one that was not tried with a real account.
  A module whose file later changes what it starts, may do or costs is left out until you turn it on again. ccx ships none yet. In a repository that brings settings for such a
  program no task is started until you have looked (`ccx held . --kind <name> --ok`), and a run is ended when the program says that it changes such a file. Nothing is started either when your own settings of that program "always allow" it more than reading ([docs/agent-modules.md](docs/agent-modules.md)).
- A `[providers.<name>]` whose `agent` is not one of ccx's own CLIs is refused with a line that says so.
- `ccx held` says of a program file or a `.env` that ccx cannot read what it starts.
- `ccx resume` of a run whose agent ccx no longer has says so in one line and how to get it back.
- `ccx way` without `--with`, and `ccx selftest` without `--agents`, no longer pick an agent that is billed per token (`dsh`): name it. `ccx selftest` that had nothing to try now ends with exit code 2.
- An agent is asked its version and login in an empty folder instead of the project.
