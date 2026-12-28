- With no explicit `--mode`, a status update such as “Fix looks good, don't touch the tests” stays read-only.
  A direct request to add pagination to the list view can still ask for an edit while sparing the tests or
  everything else. A combined limit such as “don't touch tests or edit any files” keeps it read-only.
  A completion note after a colon still counts as a report. Named limits apply to the same edit whether
  or not it ends with a test. A sentence ending in a filename can be followed by a separate instruction.
  A version change in a named file can use whole numbers, as in “Update from Node 18 to Node 20 in package.json”.
  In Chinese, asking to delete a button and then test it counts as an edit. Testing the deletion flow stays read-only.
  Explicit modes and the default are unchanged (#2046).
