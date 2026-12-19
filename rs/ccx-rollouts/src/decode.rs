//! Walk complete frames, keeping the line accumulator across frame boundaries.
//! The byte limits and the final unterminated line follow zstdlines.SCRIPT.
//! Anything but a file read in full is an error here: its caller asks Python.
use crate::{
    Checked, Limits,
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

/// The reserved bits of a compressed block's sequence modes (RFC 8878,
/// 3.1.1.3.2.1.1) are zero. ruzstd does not look; zstd refuses the file.
fn reserved_bits_clear(block: &[u8]) -> Option<bool> {
    let first = *block.first()?;
    let format = usize::from((first >> 2) & 3);
    let field = |bytes: u64| {
        let head = block.get(..bytes as usize)?;
        Some(head.iter().rev().fold(0, |n, &b| n << 8 | u64::from(b))) // up to 5 bytes
    };
    let literals = if first & 3 < 2 {
        let (bytes, shift) = [(1, 3), (2, 4), (1, 3), (3, 4)][format];
        bytes
            + if first & 3 == 1 {
                1
            } else {
                field(bytes)? >> shift
            }
    } else {
        let (bytes, bits) = [(3, 10), (3, 10), (4, 14), (5, 18)][format];
        bytes + (field(bytes)? >> (4 + bits) & ((1 << bits) - 1))
    };
    let sequences = block.get(usize::try_from(literals).ok()?..)?;
    let modes = match *sequences.first()? {
        0 => return Some(true),
        1..=127 => 1,
        128..=254 => 2,
        255 => 3,
    };
    Some(sequences.get(modes)? & 3 == 0)
}

struct Lines {
    limits: Limits,
    start: Instant,
    body: Vec<u8>,
    len: usize,
    kept: usize,
    folder: Folder,
}

impl Lines {
    fn new(limits: Limits) -> Self {
        Self {
            limits,
            start: Instant::now(),
            body: Vec::new(),
            len: 0,
            kept: 0,
            folder: Folder::new(),
        }
    }

    fn check_time(&self) -> Checked<()> {
        if self.start.elapsed() >= self.limits.timeout {
            return Err("timeout");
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
            if hit(&self.body[..self.body.len().min(HEAD)]) {
                return Err("long_needle");
            }
        } else {
            if self.len != self.body.len() {
                return Err("line_buffer");
            }
            let s = std::str::from_utf8(&self.body).map_err(|_| "utf8")?;
            if hit(&self.body) {
                self.kept = self.kept.saturating_add(self.len + 1);
                if self.kept > self.limits.out_limit {
                    return Err("out_limit");
                }
                self.folder.feed(s)?;
            }
        }
        self.body.clear();
        self.len = 0;
        Ok(())
    }

    fn frame(&mut self, src: &mut impl Read, buf: &mut [u8]) -> Checked<()> {
        let mut header = [0; 5];
        src.read_exact(&mut header[..4]).map_err(|_| "truncated")?;
        let magic = u32::from_le_bytes(header[..4].try_into().unwrap());
        if (0x184d2a50..=0x184d2a5f).contains(&magic) {
            let mut size = [0; 4];
            src.read_exact(&mut size).map_err(|_| "truncated")?;
            let mut remaining = u32::from_le_bytes(size) as usize;
            while remaining > 0 {
                self.check_time()?;
                let n = remaining.min(buf.len());
                src.read_exact(&mut buf[..n]).map_err(|_| "truncated")?;
                remaining -= n;
            }
            return Ok(());
        }
        if magic != 0xfd2fb528 {
            return Err("corrupt");
        }
        src.read_exact(&mut header[4..]).map_err(|_| "truncated")?;
        let descriptor = header[4];
        if descriptor & 0x08 != 0 {
            return Err("frame_header");
        }
        let has_size = descriptor & 0xe0 != 0;
        let mut decoder = FrameDecoder::new();
        decoder.set_max_window_size(MAX_WINDOW);
        decoder
            .init(header.as_slice().chain(&mut *src))
            .map_err(|_| "frame_header")?;
        let mut size = 0u64;
        let mut block = Vec::new();
        while !decoder.is_finished() {
            self.check_time()?;
            let mut head = [0; 3];
            src.read_exact(&mut head).map_err(|_| "truncated")?;
            let bits = u32::from_le_bytes([head[0], head[1], head[2], 0]);
            let kind = (bits >> 1) & 3;
            let len = if kind == 1 { 1 } else { (bits >> 3) as usize };
            if len > 128 << 10 {
                return Err("block");
            }
            block.resize(len, 0);
            src.read_exact(&mut block).map_err(|_| "truncated")?;
            if kind == 2 && reserved_bits_clear(&block) != Some(true) {
                return Err("block");
            }
            decoder
                .decode_blocks(
                    head.chain(&block[..]).chain(&mut *src), // src: the checksum after the last block
                    BlockDecodingStrategy::UptoBlocks(1),
                )
                .map_err(|_| "block")?;
            while decoder.can_collect() > 0 {
                self.check_time()?;
                let n = decoder.read(buf).map_err(|_| "block")?;
                if n == 0 {
                    return Err("block");
                }
                size += n as u64;
                self.consume(&buf[..n])?;
            }
        }
        if has_size && decoder.content_size() != size {
            return Err("corrupt");
        }
        if descriptor & 4 != 0
            && decoder.get_checksum_from_data() != decoder.get_calculated_checksum()
        {
            return Err("corrupt");
        }
        Ok(())
    }

    fn decode(mut self, mut src: impl BufRead) -> Checked<Rows> {
        let mut buf = vec![0; 64 << 10];
        while !src.fill_buf().map_err(|_| "unreadable")?.is_empty() {
            self.check_time()?;
            self.frame(&mut src, &mut buf)?;
        }
        if self.len > 0 {
            self.finish_line()?;
        }
        self.check_time()?;
        self.folder.finish()
    }
}

pub fn file(path: &str, limits: Limits) -> Checked<Rows> {
    let lines = Lines::new(limits);
    if !std::fs::metadata(path).map_err(|_| "unreadable")?.is_file() {
        return Err("file_type");
    }
    let f = File::open(path).map_err(|_| "unreadable")?;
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
    fn reserved_bits_after_a_five_byte_literals_header() {
        let mut block = vec![0x5e, 0xbb, 0x4b, 0xe3, 0x17]; // 24461 bytes of literals follow
        block.resize(5 + 24461, 0);
        block.extend([1, 0xfc]);
        assert_eq!(reserved_bits_clear(&block), Some(true));
        *block.last_mut().unwrap() = 2;
        assert_eq!(reserved_bits_clear(&block), Some(false));
        assert_eq!(reserved_bits_clear(&block[..9]), None);
    }

    #[test]
    fn skip_between_halves_of_a_line() {
        let mut data = raw(br#"{"type":"session_"#);
        data.extend_from_slice(b"\x5f\x2a\x4d\x18\x04\0\0\0junk");
        data.extend(raw(br#"meta","payload":{"id":"s"}}"#));
        let rows = Lines::new(LIMITS).decode(&data[..]).unwrap();
        assert!(rows.events.is_empty() && rows.quota.is_empty());
    }

    #[test]
    fn incomplete_skip_large_window_and_timeout_defer() {
        for (bytes, why) in [
            (b"\x50\x2a\x4d\x18\x08\0\0\0x".as_slice(), "truncated"),
            (b"\x28\xb5\x2f\xfd\x00\x78\x01\0\0", "frame_header"),
        ] {
            assert_eq!(Lines::new(LIMITS).decode(bytes).err(), Some(why));
        }
        let limits = Limits {
            timeout: Duration::ZERO,
            ..LIMITS
        };
        assert!(matches!(
            Lines::new(limits).decode(&raw(b"abc")[..]),
            Err("timeout")
        ));
    }
}
