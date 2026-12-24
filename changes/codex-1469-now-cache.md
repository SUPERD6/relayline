- `ccx now` retries the GitHub lookup immediately if the cache has the wrong root type or an invalid `pulls`
  field. A failed request still delays retries for five minutes unless you use `--refresh` (#1469).
  如果缓存的顶层类型或 `pulls` 字段类型有误，`ccx now` 会在下次联网读取时立即重新查询 GitHub。
  请求失败后仍会等待五分钟再重试，也可以用 `--refresh` 立即刷新。
