- The queue lock test now gives its simulated writer a short retry on Windows file conflicts. A lasting
  error still fails the test. The queue and its deadlines are unchanged (#1494).
