- When the hub folder that `~/.ccx/config.toml` names is not there (a drive that is not connected, a folder that was
  moved), no AI is started, no setting is changed and no note is added to the shared memory, as when that file cannot be
  read; until now ccx went on with an empty hub. ccx and `ccx doctor` say which folder it is. `ccx init --hub <path>`
  begins a new one. A page or a connected program that was open before the hub was moved has to be started again. A new
  installation with no such file uses the default hub as before, and a hub named with `CCX_HUB` is made when it is not
  there, as before.
- A folder in a command that ccx prints for you to copy is written the same way everywhere: between double quotes, or as
  `FOLDER` when its name holds characters that bash, cmd and PowerShell do not all read alike (`R&D`, say, or a network
  path such as `\\server\share`): put the folder in its place yourself. The text beside the command says which one it is.
