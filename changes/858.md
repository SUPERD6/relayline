- CI: the `website` workflow retries `deploy-pages` once after a 60 s wait when the first try fails, because GitHub's
  artifact listing sometimes does not show the just-uploaded `github-pages` artifact yet ("No artifacts named
  github-pages were found", about 35% of first tries in the last 40 runs; upstream actions/deploy-pages#451). A failing
  retry still fails the job. CONTRIBUTING (EN and ZH) says to start a new run, not Re-run failed jobs, after a failed
  website run (#857).
