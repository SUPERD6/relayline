- Of two runs of one job that begin in the same second, the later one now always has the larger id. Before, the order was drawn
  by lot, so `ccx q accept` could take the older of the two for the newest, and `ccx show RUN --full` could tell a job whose
  record is damaged in the wrong order (#1975). An id looks as before: date, time and four characters.
