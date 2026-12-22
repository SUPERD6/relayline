- `ccx ui`, the workbench and `ccx now` read the ledger, the boards and the queues with the owning module's own line
  reader (`ledger.read_row`, `board.read_entry`, `queue.read_event`) instead of parsers of their own; the page still
  reads only the lines added since its last refresh. A line that cannot be read (damaged, not UTF-8, or a shape this ccx
  does not know) is counted and the number is shown: a note on the home page and the overview, the count in the
  workbench's notice. One such line in a queue no longer stops the whole page; queue commands still refuse it (#1567).
- A verdict or dismissal row that names no run counts as an unreadable ledger line (`ccx doctor`) (#1567).
