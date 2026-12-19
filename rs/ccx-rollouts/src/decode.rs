//! Walk complete frames, keeping the line accumulator across frame boundaries.
//! The byte limits and the final unterminated line follow zstdlines.SCRIPT.
use crate::{
    Checked, Limits,
    Problem::{Defer, Fail},
    folder::{Folder, Rows},
};
use memchr::{memchr, memmem};
use ruzstd::decoding::{BlockDecodingStrategy, FrameDecoder};
use std::fs::File;
use std::io::{BufRead, BufReader, Read};
use std::time::Instant;

const HEAD: usize = 4096;
const MAX_WINDOW: u64 = 16 << 20;
const MAX_LINE_BUFFER: usize = 8 << 20;

fn hit(data: &[u8]) -> bool {
    [
        b"\"session_meta\"".as_slice(),
        b"\"turn_context\"",
        b"\"token_count\"",
    ]
    .iter()
    .any(|needle| memmem::find(data, needle).is_some())
}

struct Lines {
    limits: Limits,
    start: Instant,
    body: Vec<u8>,
    len: usize,
    kept: usize,
    partial: bool,
    folder: Checked<Folder>,
}

impl Lines {
    fn new(limits: Limits) -> Self {
        Self {
            limits,
            start: Instant::now(),
            body: Vec::new(),
            len: 0,
            kept: 0,
            partial: false,
            folder: Ok(Folder::new()),
        }
    }

    fn check_time(&self) -> Checked<()> {
        if self.start.elapsed() >= self.limits.timeout {
            return Err(Defer("timeout"));
        }
        Ok(())
    }

    fn consume(&mut self, mut bytes: &[u8]) -> Checked<()> {
        while !bytes.is_empty() {
            let end = memchr(b'\n', bytes).unwrap_or(bytes.len());
            self.len = self.len.saturating_add(end);
            let limit = if self.len > self.limits.max_line {
                HEAD
            } else {
                MAX_LINE_BUFFER
            };
            self.body
                .extend_from_slice(&bytes[..end.min(limit.saturating_sub(self.body.len()))]);
            if end == bytes.len() {
                break;
            }
            self.finish_line()?;
            bytes = &bytes[end + 1..];
        }
        Ok(())
    }

    fn finish_line(&mut self) -> Checked<()> {
        if self.len > self.limits.max_line {
            self.partial |= hit(&self.body[..self.body.len().min(HEAD)]);
        } else {
            if self.len != self.body.len() {
                return Err(Defer("line_buffer"));
            }
            let s = std::str::from_utf8(&self.body).map_err(|_| Defer("utf8"))?;
            if hit(&self.body) {
                self.kept = self.kept.saturating_add(self.len + 1);
                // A decoder failure takes precedence over a bad record.
                if self.kept > self.limits.out_limit {
                    self.folder = Err(Fail("out_limit"));
                } else if let Ok(folder) = &mut self.folder {
                    if let Err(e) = folder.feed(s) {
                        self.folder = Err(e);
                    }
                }
            }
        }
        self.body.clear();
        self.len = 0;
        Ok(())
    }

    fn frame(&mut self, src: &mut impl Read, buf: &mut [u8]) -> Checked<()> {
        let mut header = [0; 5];
        src.read_exact(&mut header[..4])
            .map_err(|_| Defer("truncated"))?;
        let magic = u32::from_le_bytes(header[..4].try_into().unwrap());
        if (0x184d2a50..=0x184d2a5f).contains(&magic) {
            let mut size = [0; 4];
            src.read_exact(&mut size).map_err(|_| Defer("truncated"))?;
            let mut remaining = u32::from_le_bytes(size) as usize;
            while remaining > 0 {
                self.check_time()?;
                let n = remaining.min(buf.len());
                src.read_exact(&mut buf[..n])
                    .map_err(|_| Defer("truncated"))?;
                remaining -= n;
            }
            return Ok(());
        }
        if magic != 0xfd2fb528 {
            return Err(Fail("corrupt"));
        }
        src.read_exact(&mut header[4..])
            .map_err(|_| Defer("truncated"))?;
        let descriptor = header[4];
        if descriptor & 0x08 != 0 {
            return Err(Defer("frame_header"));
        }
        let has_size = descriptor & 0xe0 != 0;
        let mut decoder = FrameDecoder::new();
        decoder.set_max_window_size(MAX_WINDOW);
        decoder
            .init(header.as_slice().chain(&mut *src))
            .map_err(|_| Defer("frame_header"))?;
        let mut size = 0u64;
        while !decoder.is_finished() {
            self.check_time()?;
            decoder
                .decode_blocks(&mut *src, BlockDecodingStrategy::UptoBlocks(1))
                .map_err(|_| Defer("block"))?;
            while decoder.can_collect() > 0 {
                self.check_time()?;
                let n = decoder.read(buf).map_err(|_| Defer("block"))?;
                if n == 0 {
                    return Err(Defer("block"));
                }
                size += n as u64;
                self.consume(&buf[..n])?;
            }
            // Stop before another block, but check the checksum if this was the last one.
            if !decoder.is_finished() && self.kept > self.limits.out_limit {
                return Err(Fail("out_limit"));
            }
        }
        if has_size && decoder.content_size() != size {
            return Err(Fail("corrupt"));
        }
        if descriptor & 4 != 0
            && decoder.get_checksum_from_data() != decoder.get_calculated_checksum()
        {
            return Err(Fail("corrupt"));
        }
        Ok(())
    }

    fn decode(mut self, mut src: impl BufRead) -> Checked<(Rows, bool)> {
        let mut buf = vec![0; 64 << 10];
        while !src.fill_buf().map_err(|_| Fail("unreadable"))?.is_empty() {
            self.check_time()?;
            self.frame(&mut src, &mut buf)?;
            if self.kept > self.limits.out_limit {
                return Err(Fail("out_limit"));
            }
        }
        if self.len > 0 {
            self.finish_line()?;
        }
        self.check_time()?;
        Ok((self.folder?.finish()?, self.partial))
    }
}

pub fn file(path: &str, limits: Limits) -> Checked<(Rows, bool)> {
    let lines = Lines::new(limits);
    if !std::fs::metadata(path)
        .map_err(|_| Fail("unreadable"))?
        .is_file()
    {
        return Err(Defer("file_type"));
    }
    let f = File::open(path).map_err(|_| Fail("unreadable"))?;
    lines.decode(BufReader::new(f))
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::time::Duration;

    const LIMITS: Limits = Limits {
        max_line: 256,
        timeout: Duration::from_secs(5),
        out_limit: 1024,
    };

    fn raw(s: &[u8]) -> Vec<u8> {
        let mut frame = vec![0x28, 0xb5, 0x2f, 0xfd, 0, 0x38];
        frame.extend_from_slice(&((s.len() << 3) | 1).to_le_bytes()[..3]);
        frame.extend_from_slice(s);
        frame
    }

    #[test]
    fn skip_between_halves_of_a_line() {
        let mut data = raw(br#"{"type":"session_"#);
        data.extend_from_slice(b"\x5f\x2a\x4d\x18\x04\0\0\0junk");
        data.extend(raw(br#"meta","payload":{"id":"s"}}"#));
        let (rows, partial) = Lines::new(LIMITS).decode(&data[..]).unwrap();
        assert!(rows.events.is_empty() && rows.quota.is_empty() && !partial);
    }

    #[test]
    fn incomplete_skip_large_window_and_timeout_defer() {
        for bytes in [
            b"\x50\x2a\x4d\x18\x08\0\0\0x".as_slice(),
            b"\x28\xb5\x2f\xfd\x00\x78\x01\0\0",
        ] {
            assert!(matches!(Lines::new(LIMITS).decode(bytes), Err(Defer(_))));
        }
        let limits = Limits {
            timeout: Duration::ZERO,
            ..LIMITS
        };
        assert!(matches!(
            Lines::new(limits).decode(&raw(b"abc")[..]),
            Err(Defer("timeout"))
        ));
    }
}
