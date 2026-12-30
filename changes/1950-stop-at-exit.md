- On Linux and macOS, ccx stops the remaining process group even when it first sees the stop request as the
  sub-agent exits or while reading a failed result. Ctrl-C during cleanup still reaches the caller. A normal exit
  without a stop request leaves those programs running as before (#1950).
