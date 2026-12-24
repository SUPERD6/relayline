- The parts of a split queue piece now share what is left of its budget after the run that asked for the split, at every
  level, and their shares are rounded down so they never add up to more than that (#1395).
