- The acceptance command (`--check`) no longer gets the AI logins on ccx's list (`ccx/childenv.py`, #1882), as sub-agents
  already did not get other vendors'. When a check fails and its output is about a login, or passes and names
  one of these variables, `check.login_hint` in the receipt says which ones ccx had taken out and how to pass one
  (`security.env_pass`); the record names them in `check.env_withheld`. Addresses, `GH_TOKEN` and names not on the list stay;
  `security.env_scrub false` restores the old inheritance. A check that calls an AI service needs its variable in
  `security.env_pass`; tests that skip without a key now skip there.
