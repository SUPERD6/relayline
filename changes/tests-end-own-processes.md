- Tests: a clean-up ends a process by its number only while that is still the process the test started. On Windows it
  could end another test's process that had been given the number meanwhile, now that test files run side by side (#1702).
