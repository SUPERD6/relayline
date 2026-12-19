//! fold v1: read one JSON object (v=1, files=[paths], optional threads,
//! max_line, file_timeout_ms, out_limit). Write LF-delimited JSON: hello,
//! one {i,status,why,events,quota} per file in order, then {done:count}.
//! Only ok/partial/fail describe a cache record. defer asks the caller to
//! use its normal decoder. Diagnostics never include input or paths.
mod decode;
mod folder;
mod json;

use std::env;
use std::ffi::OsStr;
use std::io::{self, Read, Write};
use std::process::ExitCode;
use std::sync::mpsc::sync_channel;
use std::thread;
use std::time::Duration;

#[derive(Debug)]
enum Problem {
    Fail(&'static str),
    Defer(&'static str),
}
type Checked<T> = Result<T, Problem>;

#[derive(Clone, Copy)]
struct Limits {
    max_line: usize,
    timeout: Duration,
    out_limit: usize,
}

struct Request {
    files: Vec<String>,
    threads: usize,
    limits: Limits,
}

fn request(s: &str) -> Option<Request> {
    use json::Value;
    let Value::Object(mut obj) = json::parse(s)? else {
        return None;
    };
    if obj.remove("v")?.integer()? != 1 {
        return None;
    }
    let Value::Array(paths) = obj.remove("files")? else {
        return None;
    };
    let mut files = Vec::new();
    for path in paths {
        let Value::Text(path) = path else { return None };
        if path.contains('\0') {
            return None;
        }
        files.push(path);
    }
    let mut option = |k: &str, fallback| match obj.remove(k) {
        Some(v) => usize::try_from(v.integer()?).ok(),
        None => Some(fallback),
    };
    let threads = option(
        "threads",
        thread::available_parallelism().map_or(1, usize::from),
    )?;
    let limits = Limits {
        max_line: option("max_line", 8 << 20)?,
        timeout: Duration::from_millis(option("file_timeout_ms", 300_000)? as u64),
        out_limit: option("out_limit", 512 << 20)?,
    };
    if !obj.is_empty() || threads == 0 {
        return None;
    }
    Some(Request {
        files,
        threads: threads.min(8),
        limits,
    })
}

fn fold(req: Request, mut out: impl Write) -> io::Result<()> {
    writeln!(
        out,
        r#"{{"hello":"ccx-rollouts","protocol":1,"version":"{}"}}"#,
        env!("CARGO_PKG_VERSION")
    )?;
    out.flush()?;
    let n = req.files.len();
    let workers = req.threads.min(n);
    // A rendezvous per worker bounds the number of results in memory even
    // if the first file is slow. A closed output drops all receivers.
    thread::scope(|scope| -> io::Result<()> {
        let mut receivers = Vec::new();
        for first in 0..workers {
            let (tx, rx) = sync_channel(0);
            receivers.push(rx);
            let paths = req.files.iter().skip(first).step_by(workers);
            thread::Builder::new().spawn_scoped(scope, move || {
                for path in paths {
                    let result = std::panic::catch_unwind(|| decode::file(path, req.limits))
                        .unwrap_or(Err(Problem::Defer("decoder")));
                    if tx.send(result).is_err() {
                        break;
                    }
                }
            })?;
        }
        for i in 0..n {
            let result = receivers[i % workers].recv().map_err(io::Error::other)?;
            let (status, why, rows) = match result {
                Ok((rows, false)) => ("ok", "", rows),
                Ok((rows, true)) => ("partial", "long_needle", rows),
                Err(Problem::Fail(why)) => ("fail", why, folder::Rows::default()),
                Err(Problem::Defer(why)) => ("defer", why, folder::Rows::default()),
            };
            writeln!(
                out,
                r#"{{"i":{i},"status":"{status}","why":"{why}","events":[{}],"quota":[{}]}}"#,
                rows.events, rows.quota
            )?;
            out.flush()?;
        }
        writeln!(out, r#"{{"done":{n}}}"#)?;
        out.flush()
    })
}

fn main() -> ExitCode {
    let args = env::args_os().skip(1).collect::<Vec<_>>();
    let result = if args == [OsStr::new("--about")] {
        ccx_rollouts::write_about(io::stdout().lock())
    } else if args == [OsStr::new("fold")] {
        // A caught panic still calls the default hook, which may print input.
        std::panic::set_hook(Box::new(|_| {}));
        let mut body = String::new();
        const MAX: u64 = 16 << 20;
        let req = io::stdin()
            .lock()
            .take(MAX + 1)
            .read_to_string(&mut body)
            .ok()
            .filter(|&n| n <= MAX as usize)
            .and_then(|_| request(&body));
        let Some(req) = req else {
            let _ = writeln!(io::stderr().lock(), "invalid fold request");
            return ExitCode::from(2);
        };
        fold(req, io::stdout().lock())
    } else {
        let _ = writeln!(io::stderr().lock(), "usage: ccx-rollouts --about | fold");
        return ExitCode::from(2);
    };

    match result {
        Ok(()) => ExitCode::SUCCESS,
        Err(_) => ExitCode::FAILURE,
    }
}
