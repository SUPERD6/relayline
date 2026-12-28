- On Linux and macOS, if a stop request arrives just as the sub-agent exits, ccx also stops the programs still in
  its process group. A normal exit without a stop request leaves them running as before (#1950).
