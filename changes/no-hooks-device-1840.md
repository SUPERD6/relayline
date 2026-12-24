- On Windows with Python 3.13, two write jobs at once in a repository with `core.hooksPath` set to `nul` (no hooks) no longer
  stop each other until a person says so (#1840). ccx took the missing hooks folder of the new working tree for one it cannot
  read. The practice server sets this itself, so every two jobs at once ended that way there.
