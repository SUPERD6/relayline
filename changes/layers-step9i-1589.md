- Internal: `ccx ui` hands the page the command line's own parser (`cli.parse`) instead of the page importing the command
  line, so neither the web page nor the buttons that need the person's check import the command line any more. A page
  started without it refuses such a button. Behaviour of `ccx ui` and `ccx demo` unchanged (#1589).
