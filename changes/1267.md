- Experimental (#1259, first part): a piece of a plan can name what it shares with others in `uses` (`port:3000`,
  `db:<name or path>`, `file:<path>`; task-split's template and `ccx q add --plan` take it, a bad prefix is refused
  before anything is added, with how to write it). Pieces that name the same thing never run at the same time: in one
  queue next to the `files` rule (`ccx/queue.py`), across project folders on this machine through a small claim file
  in the hub that `ccx q run` and `ccx batch` make before a piece starts and remove when it ends
  (`ccx/resources.py`), judged from ccx's own run records and process numbers. First in goes first; the later one
  waits and starts by itself when the earlier ended, failed, was stopped or lost its process; nothing is ended.
- `ccx q run` / `ccx batch` print `resource_clash` (who waited for whom; what could not be told as `unknown`, which
  never holds a piece) and a stderr line when a piece starts to wait; `ccx q ls` shows "waits for ...". With no `uses`
  and no clash the output is byte for byte what it was, and a queue file without the new fields loads and runs as before.
  `ccx q run` gives up waiting after 2 hours (the piece stays todo); `ccx batch` with `--lanes` or `--merge` does not
  apply it yet. Nothing is probed, guessed or scanned; the quota-pool half of #1259 is not done.
