use std::io::{self, Write};

/// Write the single JSON line returned by `--about`.
pub fn write_about(mut out: impl Write) -> io::Result<()> {
    writeln!(
        out,
        r#"{{"name":"{}","version":"{}","protocol":1}}"#,
        env!("CARGO_PKG_NAME"),
        env!("CARGO_PKG_VERSION")
    )
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn reports_output_failure() {
        let mut full = [0_u8; 0];
        assert!(write_about(&mut full[..]).is_err());
    }
}
