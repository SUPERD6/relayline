- Fix: a queue piece whose run stops before it writes any record (the model list refuses its model, or any other
  error) is `failed` with the reason in `summary` and no longer names a run: the folder drawn up front held no
  `run.json`, so `ccx show <id>` found nothing, `show --wait` waited on it to the timeout, and `ccx q done` failed with
  "no ccx run". The empty folder is removed (a folder with anything in it stays). A run that wrote its record before
  failing is named as before (#1141).
