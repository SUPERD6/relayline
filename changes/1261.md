- Fix: the session-start summary of a long handoff (over 2000 characters) no longer drops what was decided. Sections
  whose heading says decision / constraint / must keep / agreed (or 决定 / 约定 / 约束 / 必须保留 / 已定) are shown
  first and are not cut at 2500 characters (they are only cut, with a note, past 6000); when other sections are cut,
  the summary ends with one line saying so and which were not shown. A handoff without such a section, and a short
  one, read exactly as before (#1260).
