- CI runs the 15 headless browser UI tests in a new `ui-browser` job on Ubuntu; they were always skipped before. With
  `CCX_TEST_REQUIRE_UI_BROWSER=1` a missing or wrong `CCX_UI_BROWSER` is a failure instead of a skip (#1398).
