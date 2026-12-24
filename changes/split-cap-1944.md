- **Fixed:** `ccx q run --max-usd N` gave each part of a split queue piece the full N, also when the piece had used all of its cap. A part
  keeps its share of what was left; the command can lower it, and only `--retry ID --max-usd N` for that part raises it (#1944).
  / **修复：** `ccx q run --max-usd N` 会让拆出来的每个小块都拿满 N，连原来那块已经用完上限时也一样。现在小块保留它分到的那份；这条命令只能调低，
  要调高得用 `--retry 编号 --max-usd N` 点那一块（#1944）。
