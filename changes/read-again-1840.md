- When ccx compares a repository's git settings and hooks before and after a run and cannot read a file, it looks again for
  about a second before it stops the run (#1840). On Windows a file that another program is just writing (`git push -u` in
  another window, say) cannot be opened for that moment. A file that stays unreadable stops the run as before.
