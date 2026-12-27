- Text ccx shows or passes on: passwords are recognised in more spellings, also Chinese ones. A password in a plain
  sentence (「密码是 …」, 「密码：…」), or in Chinese that reads like one, is still not told from the other words: do not write one
  into a prompt.
- `ccx sync` copies fewer connections by itself: a word in capitals after a key option counts as the name of a variable
  only when it names a key, such as `MY_API_KEY`. For any other, ccx says which connection stayed behind and how to add
  it yourself. The backup is stricter about such words too.
- `ccx sync` knows ccx's own connection behind a start script too, by its options (`--actor` with `--room` or `--folder`).
- `ccx report --out …/summary.json` is refused before anything is written: the numbers of the report have that name.
- Two projects whose folders get the same name from Claude Code or DeepSeek: a conversation opened in a folder that is no
  longer there, or one that does not say where it was opened, is not taken by itself for either. After a folder was
  renamed, name its earlier conversations once (`--session ID`). Before, ccx took them for this project's.
- `ccx run --project PATH` and `ccx autonomy set --project PATH`: a link that leads to another folder than at the last scan is no longer taken for the project
  it led to then.
- `ccx batch` ends with 2, no longer 0, when a task was left out because its check cannot be run, or its reviewer not be asked, as written.
