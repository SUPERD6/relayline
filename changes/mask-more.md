- Text ccx shows or passes on: passwords are recognised in more spellings, also Chinese ones. A password in a plain
  sentence (「密码是 …」) is still not told from the other words: do not write one into a prompt.
- `ccx sync` copies fewer connections by itself: a word in capitals after a key option counts as the name of a variable
  only when it names a key, such as `MY_API_KEY`. For any other, ccx says which connection stayed behind and how to add
  it yourself. The backup is stricter about such words too.
- `ccx sync` knows ccx's own connection behind a start script too.
- `ccx report --out …/summary.json` is refused before anything is written: the numbers of the report have that name.
