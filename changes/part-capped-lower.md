- **A lower cap for one part of a split piece no longer lets the whole cost more.** A `--max-usd` named for one part (`ccx q run
  --retry ID --max-usd N`) was counted as money beside the cap the parts share, also when it was less than the part could have
  used anyway. Now such a part is paid from the shared cap like the others, and only a cap that gives it more counts beside it.
  Line of #2354.
