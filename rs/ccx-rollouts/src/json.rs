//! Small, bounded JSON reader for protocol v1. Reject duplicate decoded keys,
//! unpaired surrogates and ambiguous numbers. Keep the exact quota lexeme so
//! Python's own JSON reader still decides its type and rounding.
use std::collections::BTreeMap;
use std::str::Chars;

#[derive(Debug)]
pub enum Value {
    Null,
    Bool(bool),
    Number(String),
    Text(String),
    Array(Vec<Self>),
    Object(BTreeMap<String, Self>),
}

impl Value {
    pub fn text(&self) -> Option<&str> {
        match self {
            Self::Text(s) => Some(s),
            _ => None,
        }
    }

    pub fn integer(&self) -> Option<i64> {
        match self {
            Self::Number(n) => n.parse().ok(),
            _ => None,
        }
    }

    pub fn empty(&self) -> bool {
        match self {
            Self::Null => true,
            Self::Bool(b) => !b,
            Self::Number(n) => n.parse::<f64>() == Ok(0.0),
            Self::Text(s) => s.is_empty(),
            Self::Array(a) => a.is_empty(),
            Self::Object(o) => o.is_empty(),
        }
    }
}

pub fn parse(s: &str) -> Option<Value> {
    let mut p = Parser {
        input: s.chars(),
        left: 65536,
    };
    let value = p.value(0)?;
    p.space();
    p.input.as_str().is_empty().then_some(value)
}

struct Parser<'a> {
    input: Chars<'a>,
    left: usize,
}

impl Parser<'_> {
    fn take(&mut self, c: char) -> bool {
        if self.input.as_str().starts_with(c) {
            self.input.next();
            true
        } else {
            false
        }
    }

    fn space(&mut self) {
        while self.input.as_str().starts_with([' ', '\r', '\n', '\t']) {
            self.input.next();
        }
    }

    fn value(&mut self, depth: usize) -> Option<Value> {
        if depth > 48 || self.left == 0 {
            return None;
        }
        self.left -= 1;
        self.space();
        match self.input.clone().next()? {
            '{' => {
                self.input.next();
                let mut obj = BTreeMap::new();
                self.space();
                if !self.take('}') {
                    loop {
                        self.space();
                        let key = self.string()?;
                        self.space();
                        if !self.take(':') || obj.insert(key, self.value(depth + 1)?).is_some() {
                            return None;
                        }
                        self.space();
                        if self.take('}') {
                            break;
                        }
                        self.take(',').then_some(())?;
                    }
                }
                Some(Value::Object(obj))
            }
            '[' => {
                self.input.next();
                let mut a = Vec::new();
                self.space();
                if !self.take(']') {
                    loop {
                        a.push(self.value(depth + 1)?);
                        self.space();
                        if self.take(']') {
                            break;
                        }
                        self.take(',').then_some(())?;
                    }
                }
                Some(Value::Array(a))
            }
            '"' => self.string().map(Value::Text),
            'n' => self.literal("null", Value::Null),
            't' => self.literal("true", Value::Bool(true)),
            'f' => self.literal("false", Value::Bool(false)),
            _ => self.number(),
        }
    }

    fn literal(&mut self, s: &str, v: Value) -> Option<Value> {
        self.input = self.input.as_str().strip_prefix(s)?.chars();
        Some(v)
    }

    fn digits(&mut self) -> Option<()> {
        let start = self.input.as_str().len();
        while self
            .input
            .as_str()
            .as_bytes()
            .first()
            .is_some_and(u8::is_ascii_digit)
        {
            self.input.next();
        }
        (self.input.as_str().len() < start).then_some(())
    }

    fn number(&mut self) -> Option<Value> {
        let start = self.input.as_str();
        self.take('-');
        if !self.take('0') {
            self.digits()?;
        }
        if self.take('.') {
            self.digits()?;
        }
        if self.take('e') || self.take('E') {
            if !self.take('-') {
                self.take('+');
            }
            self.digits()?;
        }
        let n = &start[..start.len() - self.input.as_str().len()];
        if n.len() > 64 || n.parse::<f64>().ok()?.abs() >= (1_u64 << 53) as f64 {
            return None;
        }
        Some(Value::Number(n.to_owned()))
    }

    fn hex4(&mut self) -> Option<u32> {
        let mut v = 0;
        for _ in 0..4 {
            v = v * 16 + self.input.next()?.to_digit(16)?;
        }
        Some(v)
    }

    fn unicode(&mut self) -> Option<char> {
        let mut v = self.hex4()?;
        if (0xd800..=0xdbff).contains(&v) {
            if !self.take('\\') || !self.take('u') {
                return None;
            }
            let low = self.hex4()?;
            if !(0xdc00..=0xdfff).contains(&low) {
                return None;
            }
            v = 0x10000 + (v - 0xd800) * 1024 + (low - 0xdc00);
        }
        char::from_u32(v)
    }

    fn string(&mut self) -> Option<String> {
        self.take('"').then_some(())?;
        let mut out = String::new();
        loop {
            out.push(match self.input.next()? {
                '"' => return Some(out),
                '\\' => match self.input.next()? {
                    c @ ('"' | '\\' | '/') => c,
                    'b' => '\x08',
                    'f' => '\x0c',
                    'n' => '\n',
                    'r' => '\r',
                    't' => '\t',
                    'u' => self.unicode()?,
                    _ => return None,
                },
                '\0'..='\x1f' => return None,
                c => c,
            });
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn strict_subset() {
        for s in [
            r#"{"a":0,"\u0061":1}"#,
            r#""\ud800""#,
            r#""\udc00""#,
            "[1,]",
            "NaN",
            "1e999",
            "01",
            "0.",
            ".3",
            "-+2",
            "1e",
            "9007199254740993",
            "null true",
        ] {
            assert!(parse(s).is_none(), "{s}");
        }
        assert_eq!(parse(r#""a\ud83d\ude00""#).unwrap().text(), Some("a😀"));
        assert!(parse(" [0,-0,3.0,5E-1,true,null] \r").is_some());
    }
}
