- Internal: `ccx ui` hands the page the command line's own parser (`cli.parse`) instead of the page importing the command
  line, so the command line, the web page and the buttons that need the person's check no longer import each other in a
  circle. A page started without it refuses such a button. Behaviour of `ccx ui` and `ccx demo` unchanged (#1589).
