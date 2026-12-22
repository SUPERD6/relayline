- An archived Claude session can be restored and resumed again after the archive was copied, moved to another disk or
  put back from a backup. ccx recognised the saved file only by its device and file number, so a copy with the same
  content was refused for good. It now also keeps the size and a digest of the first and last 64 KB, and no longer
  compares the device number. A different or cut-off file is still refused. Existing entries gain the digest at the next
  clean-up while the saved file is still the same one.
