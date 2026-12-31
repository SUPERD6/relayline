- Experimental `ccx project prepare "npm ci"`: one command that gets every new worktree of the project ready before its agent
  starts. Without one nothing runs, as before. Only the person sets it, it is kept outside the project, and it waits for
  another yes when the scripts behind it changed. When it fails no agent starts (#1600).
