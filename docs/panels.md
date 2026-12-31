# Read-only panels in `ccx ui --overview`

English · [中文](panels.zh.md)

The overview and `/runs/<id>` load `/panels/shell.js` and the registered scripts, including
`/panels/quota.js`. The shell sends the existing heartbeat independently of `/api/data`. The workbench
serves neither these scripts nor the panel API. The single HTML file from `ccx ui --export` omits live
panels and makes no requests.

The two panel scripts load asynchronously in either order. After five seconds without a script the
page offers Retry. If the shell itself is late, the main page keeps sending heartbeats until it takes over.
When session storage is blocked or read-only, the main page can handle the shell's heartbeat and read requests
in memory. It removes the connection token from the address bar as usual. The Retry prompt appears
only on pages that show panels.
For an initial `loading` response, the panel polls every two seconds for up to ten seconds. Continued
waiting then shows a timeout and Retry. Automatic retries back off from 30 seconds to five minutes.

Only an HTTP 200 response with the expected panel, schema, state and valid rows can update a reading.
An older timestamp or an error leaves the displayed numbers and their original time intact. A retained
snapshot may still report a newly unreadable source. Unknown error codes get a generic explanation.
The status region announces source failures and fallback settings without announcing each change of age.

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
Codex reports `primary` and `secondary`. Claude reports `five_hour`, `seven_day` and other window identifiers.
Identifiers start with an ASCII letter or digit and contain up to 64 letters, digits, underscores or hyphens.
An invalid label becomes null without dropping its reading. `minutes` is the window length when known.
Invalid durations become null in both live views and the offline export. `used` is a fraction.
1 is all of it, more means overdrawn. `read_at` and `resets_at` are Unix seconds.
An unknown number is null. `skipped` counts damaged records per vendor across the scanned files.
It repeats on each window, so count it once per vendor.

`data.sources` maps vendor to `ok` (readings), `empty` (no usable readings), `partial` (some files
unreadable but some readings available) or `unreadable` (a read failed and no readings were available).
An expired window can have a reading but no current value. While one vendor still has a current value the panel
stays `ok`, and `sources` names the vendor that could not be read. With none left it is `read_error` and keeps the
last rows next to the current `sources`.
