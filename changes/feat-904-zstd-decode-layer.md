- Compressed Codex sessions, step 1 of #904: a new module `ccx/zstdlines.py` that reads the lines of
  `rollout-*.jsonl.zst` files (Python >= 3.14 standard library, or one Node process with zlib zstd for a batch of
  files). Experimental, and nothing calls it yet: no command reads compressed sessions, so every output stays what it
  was (`codex_compressed_unread` keeps its meaning). `ccx doctor` has one more row, `zstd decoder` (info), saying which
  decoder would be used; it starts no process. The env var `CCX_ZSTD_DECODER=none` is an experimental way to say "no
  decoder here" (any other value means automatic); `docs/advanced.md` and `docs/DESIGN.md` describe it and the limits.
  No command or option was removed or changed. CI: the Ubuntu / Python 3.13 test cell now installs Node 24 so the real
  decoding tests run there.
