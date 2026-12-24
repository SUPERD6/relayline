use std::env;
use std::ffi::OsStr;
use std::io::{self, Write};
use std::process::ExitCode;

fn main() -> ExitCode {
    if !env::args_os().skip(1).eq([OsStr::new("--about")]) {
        let _ = writeln!(io::stderr().lock(), "usage: ccx-rollouts --about");
        return ExitCode::from(2);
    }

    match ccx_rollouts::write_about(io::stdout().lock()) {
        Ok(()) => ExitCode::SUCCESS,
        Err(_) => ExitCode::FAILURE,
    }
}
