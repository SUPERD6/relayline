- `ccx q run`: a piece that goes on in its conversation keeps it when its start fails once before an AI was asked (a lock
  held too long, a file that cannot be read for a moment). It still counts as a try; before, the piece was done again from
  the start. If the next start fails the same way, the one after that begins anew (#2145).
