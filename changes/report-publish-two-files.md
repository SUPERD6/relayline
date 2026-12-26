- `ccx report --publish` commits and pushes its two files and nothing else. When other files are staged in that
  repository, or commits that change other files are not at the remote yet, it stops and says which. A repository on
  GitHub must be private: ccx asks through `gh`, which is now needed there, and publishes nothing when it cannot find out
  (another site cannot be asked: the answer says so). It publishes the page `--out` named, and a report that could not be
  pushed goes with the next one.
