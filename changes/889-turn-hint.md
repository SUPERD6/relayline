- `ccx turn`: a long-conversation hint that fails now costs only the hint; before, with no finished-run notice, the
  whole turn's output was lost, including board messages already marked read. A later step that fails after
  messages were read keeps them too. One line on stderr names the error type. (#889)
