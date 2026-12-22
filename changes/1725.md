- DeepSeek Harness (`--to dsh`): a permission default saved in its `headless` profile or in `$DSH_HOME/cordis.patch.yml` ("Full
  access") no longer wins over the read-only or write mode ccx asks for. A session from before keeps what it started with: begin a
  new one with `--new`. Found by reading its source, 0.2.1-rc.3 and 0.3.0-rc.4; tested with a stand-in, not with the real program.
  A run that ended early says why in one word (`turn ended: aborted`).
