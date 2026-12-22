- Queue pieces that run side by side are held out of the queue's budget before they end, so `ccx q run --max N` no
  longer starts several at once that do not fit in it together. A piece that does not fit waits for a running one (#1571).
  Writers that take turns because of the budget still get a worktree each.
