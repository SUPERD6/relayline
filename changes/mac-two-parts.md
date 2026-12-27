- CI runs the tests on macOS in two parts, each test file in exactly one of them: the whole took up to 108 of its 120
  minutes. No test is taken out and the time limit stays. (#2023)
- The check that nothing parses a run record on its own looks at each source file once instead of once for every
  function in it: the slowest test of the suite on Linux, with the same result. (#2022)
