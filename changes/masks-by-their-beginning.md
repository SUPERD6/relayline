- `ccx run`, `ccx now` and whatever else masks passwords in a text start about 0.3 s sooner (measured on Linux, with a
  stand-in for the AI: 0.86 s to 0.55 s for a small `ccx run`): the long patterns are no longer compiled for a text in which
  nothing begins as they do. What is masked is the same.
