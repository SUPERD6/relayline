- Changed: `ccx route` prints who would do the work, why, the odds and about what it costs, and no longer a row of zeros for every
  model without a record here (20,876 characters before, 1,111 now, for one and the same question). `ccx route --full`, or
  `output.lead full`, prints every field as before; what stays has the same name and kind of value.
- Changed: each receipt of `ccx batch` leaves out what is empty and how the model was picked, as the one of `ccx run` does (#1852):
  696 characters for a piece that took 1,688. A named agent without a price is still said. `output.lead full` keeps them.
