- The pages of `ccx ui` that said something that was not so, or did it to another job (found in a review of all code):
  - Raising a cap by hand: an amount below 0.01 USD is refused. 0.004 was written as `0.00`, which means no cap (#2083).
  - A slow answer about one button no longer lands in the box of the button pressed after it, where confirming did the first
    one's action (#2086). A failure whose box is not on the screen any more is said at the top, and a command that ran is not
    called failed because the page could not be read again after it.
  - A reply that is written while the one before it is on its way stays, and one that did not get there is still shown (#2087).
  - The workbench page says "at least" for tokens and cost of which only a part could be read back (#2084).
  - The chat page counts what has stopped and what is still stopping apart (#2085). Its "stop everything", and `stop` with
    `all` of the shared interface, also name jobs that had ended before and left a program running (#2079; Linux and macOS,
    as `ccx stop --all`), and say so again when the same call is sent once more.
