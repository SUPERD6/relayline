- Of two runs of one job that begin in the same second, the later one now has the larger id (when they are more than
  4 ms apart, 16 ms on Windows before Python 3.13). Before, their order was drawn by lot, so `ccx q accept` could take the older of the
  two for the newest, and `ccx show RUN --full` could tell a job with a damaged record in the wrong order (#1975). An id looks
  as before: date, time and four characters. Runs of an older ccx that began in the same second stay in either order.
