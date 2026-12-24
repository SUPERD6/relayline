- **Fixed:** `ccx q run --max-usd N` gave each part of a split queue piece the full N, also when the piece had used all of its cap. A part
  now gets no more than its share of what was left; one that has stopped at it goes on with `--retry ID --max-usd N` (#1944).
  / **修复：** `ccx q run --max-usd N` 会让拆出来的每个小块都拿满 N，连原来那块已经用完上限时也一样。现在小块最多拿到它分到的那份；用完停下的，
  用 `--retry 编号 --max-usd N` 点那一块接着做（#1944）。
