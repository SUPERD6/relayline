# Read-only panels in `ccx ui`

English · [中文](panels.zh.md)

The overview and `/runs/<id>` load `/panels/shell.js` and the registered scripts, including
`/panels/quota.js`. The shell sends the existing heartbeat independently of `/api/data`. The workbench
serves neither these scripts nor the panel API. The single HTML file from `ccx ui --export` omits live
panels and makes no requests.

## GET /api/panel/quota

Send the page's `X-CCX-Token` to the same loopback host and port. A bad Host or a missing or wrong
token gets 403. An unregistered name gets 404. A registered read returns JSON with HTTP 200, even when
the panel fails. No read starts a quota probe or writes a cache to disk.

| Field | Meaning |
|---|---|
| `panel`, `schema` | Registered name and integer data version. The only panel is `quota`, version 1. |
| `ok` | True when the read completed and the data passed validation. |
| `state` | `ok` has a current value. `unknown` means the read succeeded without a current value. `loading` is the first read still pending. `read_error` means a read failed or timed out after an earlier result. |
| `as_of`, `stale` | Unix seconds when the server collected the snapshot, or null. A reused snapshot keeps its original time and sets `stale` to true. |
| `config_stale` | True if the display used the last readable configuration or, on first failure, the built-in defaults. |
| `data` | Validated snapshot, or null when unavailable. Check `state` even when data is present. |
| `why_code` | Failure reason below. Exception messages and local paths stay off the wire. |

| Reason | Meaning |
|---|---|
| `timeout` | The read is still running. Polls that overlap share one read and wait for it until two seconds after it started. After that each is answered at once. |
| `read_error` | A source could not be read or collection raised an exception. |
| `bad_shape` | The answer failed validation, for example a missing field. |
| `config` | The server could not prepare a context even with fallback. |

Each panel, project and time range has its own reader, at most one daemon worker and one last good
snapshot. A timeout stops waiting. The worker can finish later and update only its own snapshot.
The next poll can retry a failed read. A stuck worker cannot keep the process alive.

## Quota data, schema 1

`data.rows` has one row per window or a placeholder with a null window. `vendor` is `codex` or `claude`.
Codex reports `primary` and `secondary`. Claude reports `five_hour`, `seven_day` and any other window it names, as is. `minutes` is the
window length when known. `used` is a fraction: 1 is all of it, more means overdrawn. `read_at` and `resets_at` are Unix seconds.
An unknown number is null. `skipped` counts damaged records per vendor across the scanned files.
It repeats on each window, so count it once per vendor.

`data.sources` maps vendor to `ok` (readings), `empty` (no usable readings), `partial` (some files
unreadable but some readings available) or `unreadable` (a read failed and no readings were available).
An expired window can have a reading but no current value. While one vendor still has a current value the panel
stays `ok`, and `sources` names the vendor that could not be read. With none left it is `read_error` and keeps the
last rows next to the current `sources`.
