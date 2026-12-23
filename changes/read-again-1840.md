- When ccx compares a repository's git settings around a run and cannot read a settings file or a hooks folder, it reads
  that one again for about a second before it stops the run (#1840). On Windows a file that another program is just writing
  (`git push -u` in another window, say) cannot be opened for that moment. What stays unreadable stops the run as before.
