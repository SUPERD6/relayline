- On Windows, `ccx undo --apply` holds the recovery folders in place while saving tracked files and files
  that exist only in the Git index. It supports long backup paths and long source paths that Git can handle.
  Undo checks a symbolic link's text before and after publishing the backup and verifies the backup's identity
  before restoring the file. It checks the bytes of each regular copy and rechecks case-only renames.
  If a file is moved after preview or edited during another backup, undo skips that file and retains its staged
  entry. Previously checked copies stay protected through the remaining comparisons. Index-only backups
  stay protected until the staged entry is removed. Undo also checks for files that reappeared and
  newer staged versions, including parent or child entries. It compares working file contents before
  unstaging and keeps staged edits to tracked files that no longer have a working copy.
  A partial result lists which entries stayed in the index. Undo keeps earlier copies intact, can discard
  its own read-only copy after a conflict without changing file attributes and reports temporary folders
  it could not remove.
  If inspection or backup fails, undo names the affected files and preserves their working and staged copies,
  including both spellings of a case-only rename. A staged file hidden by a blocked parent or replaced by a
  directory stays in the index. Submodule pointers (gitlinks) are handled as before. Undo skips a checkout
  that would displace a retained staged addition above or below the path and continues with independent files (#1471).
  在 Windows 上，`ccx undo --apply` 备份已跟踪文件和仅存于暂存区的文件时会锁定相关目录，
  支持长备份路径和 Git 能处理的长源路径。备份就位前后都会检查符号链接的目标文本，恢复前还会核对备份身份。
  普通文件备份会逐字节核对，备份后会再检查仅大小写不同的改名。
  预览后文件被移走，或备份期间又有修改，就跳过它并保留暂存内容。比对期间保护已核对的文件。
  如果文件只存在于暂存区，撤销暂存前会一直保护它的备份。恢复前复查原本缺失的路径。
  撤销暂存前再核对版本和工作文件内容。暂存改动没有工作副本，或出现冲突的父子路径时，会保留暂存项。
  部分完成时只列出仍在暂存区的条目。
  发生冲突时会保留已有备份，可在不改文件属性的情况下移除自己的只读副本，并提示未能移除的临时目录。
  检查或备份失败时会列出受影响的文件，保留工作区和暂存区的内容。仅大小写不同的改名会同时保护新旧名称。
  父路径受阻或文件被目录替代时保留暂存文件，子模块指针（gitlink）仍按原方式处理。
  如果恢复父路径或子路径会移除应保留的新增暂存条目，撤销会跳过冲突路径并继续处理其他独立文件。
