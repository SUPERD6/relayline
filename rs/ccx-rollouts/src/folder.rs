//! The subset of usage.RolloutFolder that does not need Python conversions.
use crate::json::{self, Value};
use crate::{
    Checked,
    Problem::{Defer, Fail},
};
use std::fmt::Write;

// .get on a record, or on a nested field Python reads as (value or {}).
fn get<'a>(obj: &'a Value, key: &str) -> Checked<&'a Value> {
    match obj {
        Value::Object(map) => Ok(map.get(key).unwrap_or(&Value::Null)),
        v if v.empty() => Ok(&Value::Null),
        _ => Err(Fail("bad_record")),
    }
}

// Only short identifiers go on stdout. In particular, never substitute the
// filename for a missing session id. These characters need no JSON escaping.
fn identifier(v: &Value) -> Checked<String> {
    let s = v.text().ok_or(Defer("identifier"))?;
    if s.len() > 256
        || !s
            .bytes()
            .all(|c| c.is_ascii_alphanumeric() || b"_.:-?".contains(&c))
    {
        return Err(Defer("identifier"));
    }
    Ok(format!("\"{s}\""))
}

fn time(v: &Value) -> Checked<Option<f64>> {
    if v.empty() {
        return Ok(None);
    }
    v.text()
        .and_then(timestamp)
        .map(Some)
        .ok_or(Defer("timestamp"))
}

// Extended ISO only, with an explicit zone. Compute a single integer count
// of microseconds, as for timedelta.total_seconds(). In this year range it
// converts to f64 exactly before the one correctly rounded division.
fn timestamp(s: &str) -> Option<f64> {
    if !s.is_ascii()
        || s.len() < 20
        || &s[4..5] != "-"
        || &s[7..8] != "-"
        || &s[10..11] != "T"
        || &s[13..14] != ":"
        || &s[16..17] != ":"
    {
        return None;
    }
    fn digits(s: &str) -> Option<i64> {
        if !s.bytes().all(|c| c.is_ascii_digit()) {
            return None;
        }
        s.parse().ok()
    }
    let year = digits(&s[..4])?;
    let month = digits(&s[5..7])?;
    let day = digits(&s[8..10])?;
    let h = digits(&s[11..13])?;
    let m = digits(&s[14..16])?;
    let sec = digits(&s[17..19])?;
    if !(1970..=2199).contains(&year) || !(1..=12).contains(&month) || h > 23 || m > 59 || sec > 59
    {
        return None;
    }
    let leap = year % 4 == 0 && (year % 100 != 0 || year % 400 == 0);
    let lengths = [
        31,
        28 + i64::from(leap),
        31,
        30,
        31,
        30,
        31,
        31,
        30,
        31,
        30,
        31,
    ];
    let index = month as usize - 1;
    if !(1..=lengths[index]).contains(&day) {
        return None;
    }
    let leaps = |y: i64| y / 4 - y / 100 + y / 400;
    let days = 365 * (year - 1970) + leaps(year - 1) - leaps(1969)
        + lengths[..index].iter().sum::<i64>()
        + day
        - 1;
    let tail = &s[19..];
    let (fraction, offset) = if let Some(f) = tail.strip_suffix('Z') {
        (f, 0)
    } else {
        let (f, z) = tail.split_at_checked(tail.len().checked_sub(6)?)?;
        let sign = match &z[..1] {
            "+" => 1,
            "-" => -1,
            _ => return None,
        };
        let zh = digits(&z[1..3])?;
        let zm = digits(&z[4..])?;
        if &z[3..4] != ":" || zh > 23 || zm > 59 {
            return None;
        }
        (f, sign * (zh * 60 + zm))
    };
    let us = if fraction.is_empty() {
        0
    } else {
        let f = fraction.strip_prefix('.')?;
        if f.len() > 6 {
            return None;
        }
        digits(f)? * 10_i64.pow(6 - f.len() as u32)
    };
    let seconds = ((days * 24 + h) * 60 + m - offset) * 60 + sec;
    Some((seconds * 1_000_000 + us) as f64 / 1_000_000.0)
}

type Tokens = [i64; 3];

fn tokens(v: &Value) -> Checked<Tokens> {
    let mut result = [0; 3];
    for (i, k) in ["input_tokens", "cached_input_tokens", "output_tokens"]
        .iter()
        .enumerate()
    {
        let n = get(v, k)?;
        if !n.empty() {
            result[i] = n.integer().ok_or(Defer("conversion"))?;
        }
    }
    Ok(result)
}

fn number(v: &Value) -> Checked<&str> {
    match v {
        Value::Null => Ok("null"),
        Value::Number(n) => Ok(n),
        _ => Err(Defer("quota")),
    }
}

#[derive(Default)]
pub struct Rows {
    pub events: String,
    pub quota: String,
}

pub struct Folder {
    sid: Option<String>,
    parent: String,
    model: String,
    start: Option<f64>,
    prev: Tokens,
    last_seen: Option<Tokens>,
    rows: Rows,
    needs_filename: bool,
}

impl Folder {
    pub fn new() -> Self {
        Self {
            sid: None,
            parent: "null".into(),
            model: "\"?\"".into(),
            start: None,
            prev: [0; 3],
            last_seen: None,
            rows: Rows::default(),
            needs_filename: false,
        }
    }

    pub fn feed(&mut self, line: &str) -> Checked<()> {
        let e = json::parse(line).ok_or(Defer("json"))?;
        if !matches!(e, Value::Object(_)) {
            return Err(Fail("bad_record"));
        }
        let t = time(get(&e, "timestamp")?)?;
        let pl = get(&e, "payload")?;
        match get(&e, "type")?.text() {
            Some("session_meta") => {
                let id = get(pl, "id")?;
                if !id.empty() {
                    self.sid = Some(identifier(id)?);
                }
                if self.sid.is_none() {
                    return Err(Defer("identifier"));
                }
                self.start = time(get(pl, "timestamp")?)?.filter(|&t| t != 0.0).or(t);
                let source = get(pl, "source")?;
                self.parent = "null".into();
                if matches!(source, Value::Object(_)) {
                    let spawn = get(get(source, "subagent")?, "thread_spawn")?;
                    let parent = get(spawn, "parent_thread_id")?;
                    if !matches!(parent, Value::Null) {
                        self.parent = identifier(parent)?;
                    }
                }
            }
            Some("turn_context") => {
                let model = get(pl, "model")?;
                if !model.empty() {
                    self.model = identifier(model)?;
                }
            }
            Some("event_msg") if get(pl, "type")?.text() == Some("token_count") => {
                self.count(pl, t)?;
            }
            _ => {}
        }
        // Bound the expanded record too: one long id could be repeated in every event.
        if self.rows.events.len() + self.rows.quota.len() > 8 << 20 {
            return Err(Defer("record_size"));
        }
        Ok(())
    }

    fn count(&mut self, pl: &Value, t: Option<f64>) -> Checked<()> {
        let info = get(pl, "info")?;
        let total = get(info, "total_token_usage")?;
        if let Some(ts) = t {
            let limits = get(pl, "rate_limits")?;
            for win in ["primary", "secondary"] {
                let w = get(limits, win)?;
                let used = get(w, "used_percent")?;
                if !matches!(used, Value::Null) {
                    let minutes = number(get(w, "window_minutes")?)?;
                    let resets = number(get(w, "resets_at")?)?;
                    let used = number(used)?;
                    let q = &mut self.rows.quota;
                    if !q.is_empty() {
                        q.push(',');
                    }
                    write!(q, r#"[{ts:?},"{win}",{minutes},{used},{resets}]"#).unwrap();
                }
            }
        }
        let base = self.prev;
        let cur = if total.empty() {
            let last = get(info, "last_token_usage")?;
            if last.empty() {
                return Ok(());
            }
            let lt = tokens(last)?;
            if self.last_seen.replace(lt) == Some(lt) {
                return Ok(());
            }
            let mut cur = base;
            for i in 0..3 {
                cur[i] = base[i].checked_add(lt[i]).ok_or(Defer("overflow"))?;
                if cur[i].unsigned_abs() >= 1 << 53 {
                    return Err(Defer("overflow"));
                }
            }
            cur
        } else {
            tokens(total)?
        };
        self.prev = cur; // inherited history and counter resets also advance the baseline
        let Some(ts) = t else { return Ok(()) };
        if self.start.is_some_and(|s| ts < s) || base == cur || (0..3).any(|i| cur[i] < base[i]) {
            return Ok(());
        }
        let Some(sid) = &self.sid else {
            self.needs_filename = true;
            return Ok(());
        };
        let cached = cur[1] - base[1];
        let fresh = (cur[0] - base[0] - cached).max(0);
        let output = cur[2] - base[2];
        let (parent, model) = (&self.parent, &self.model);
        let events = &mut self.rows.events;
        if !events.is_empty() {
            events.push(',');
        }
        write!(
            events,
            "[{ts:?},{sid},{parent},{model},{fresh},{cached},{output}]"
        )
        .unwrap();
        Ok(())
    }

    pub fn finish(self) -> Checked<Rows> {
        if self.sid.is_none() {
            return Err(Fail("no_meta"));
        }
        if self.needs_filename {
            return Err(Defer("identifier"));
        }
        Ok(self.rows)
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn explicit_zones_only() {
        assert_eq!(
            timestamp("2000-02-29T01:30:00.123456+01:30"),
            Some(951782400.123456)
        );
        for s in [
            "2100-02-29T00:00:00Z",
            "2026-03-01T00:01:02",
            "2025-01-01T24:00:00Z",
            "2026-01-01T00:01:02.1234567Z",
            "2026-01-01T00:00:00+00:60",
        ] {
            assert!(timestamp(s).is_none());
        }
    }
}
