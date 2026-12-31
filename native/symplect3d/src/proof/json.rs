//! A strict reader for the JSON of proofs. It accepts no comments, no other top-level text, no
//! duplicate keys and no deep nesting. Writing is the job of [crate::machine::Json].

use std::fmt;

/// Deeper than any proof.
const MAX_DEPTH: u32 = 8;

#[derive(Debug, PartialEq)]
pub(crate) enum Value {
    Null,
    Bool(bool),
    /// As written, so that whole numbers keep all digits.
    Number(String),
    Text(String),
    List(Vec<Value>),
    Object(Vec<(String, Value)>),
}

pub(crate) fn parse(text: &str) -> Result<Value, Error> {
    let mut parser = Parser { rest: text };
    let value = parser.value(0)?;
    parser.blank();
    if parser.rest.is_empty() {
        Ok(value)
    } else {
        Err(Error("text after the value"))
    }
}

#[derive(Debug)]
pub(crate) struct Error(&'static str);

impl fmt::Display for Error {
    fn fmt(&self, f: &mut fmt::Formatter) -> fmt::Result {
        write!(f, "not valid JSON: {}", self.0)
    }
}

struct Parser<'a> {
    rest: &'a str,
}

impl Parser<'_> {
    fn blank(&mut self) {
        self.rest = self.rest.trim_start_matches([' ', '\n', '\r', '\t']);
    }

    /// Takes `token` if it comes next.
    fn take(&mut self, token: &str) -> bool {
        self.blank();
        match self.rest.strip_prefix(token) {
            Some(rest) => {
                self.rest = rest;
                true
            }
            None => false,
        }
    }

    fn expect(&mut self, token: &str) -> Result<(), Error> {
        if self.take(token) {
            Ok(())
        } else {
            Err(Error("unexpected character"))
        }
    }

    fn value(&mut self, depth: u32) -> Result<Value, Error> {
        if depth > MAX_DEPTH {
            return Err(Error("nested too deeply"));
        }
        if self.take("{") {
            let mut fields: Vec<(String, Value)> = Vec::new();
            let mut names = std::collections::HashSet::new();
            if self.take("}") {
                return Ok(Value::Object(fields));
            }
            loop {
                self.expect("\"")?;
                let name = self.string()?;
                if !names.insert(name.clone()) {
                    return Err(Error("duplicate key"));
                }
                self.expect(":")?;
                fields.push((name, self.value(depth + 1)?));
                if self.take("}") {
                    return Ok(Value::Object(fields));
                }
                self.expect(",")?;
            }
        }
        if self.take("[") {
            let mut items = Vec::new();
            if self.take("]") {
                return Ok(Value::List(items));
            }
            loop {
                items.push(self.value(depth + 1)?);
                if self.take("]") {
                    return Ok(Value::List(items));
                }
                self.expect(",")?;
            }
        }
        if self.take("\"") {
            return self.string().map(Value::Text);
        }
        for (word, value) in [
            ("null", Value::Null),
            ("true", Value::Bool(true)),
            ("false", Value::Bool(false)),
        ] {
            if self.take(word) {
                return Ok(value);
            }
        }
        self.number()
    }

    fn number(&mut self) -> Result<Value, Error> {
        let end = self
            .rest
            .find(|c: char| !matches!(c, '0'..='9' | '-' | '+' | '.' | 'e' | 'E'))
            .unwrap_or(self.rest.len());
        let (word, rest) = self.rest.split_at(end);
        let digits = |text: &str| !text.is_empty() && text.bytes().all(|b| b.is_ascii_digit());
        let plain = word.strip_prefix('-').unwrap_or(word);
        let (plain, exponent) = match plain.split_once(['e', 'E']) {
            Some((plain, exponent)) => (plain, Some(exponent)),
            None => (plain, None),
        };
        let (whole, fraction) = match plain.split_once('.') {
            Some((whole, fraction)) => (whole, Some(fraction)),
            None => (plain, None),
        };
        let valid = digits(whole)
            && (whole == "0" || !whole.starts_with('0'))
            && fraction.is_none_or(digits)
            && exponent.is_none_or(|e| digits(e.strip_prefix(['+', '-']).unwrap_or(e)));
        if !valid {
            return Err(Error("invalid value"));
        }
        self.rest = rest;
        Ok(Value::Number(word.to_owned()))
    }

    /// The text after an opening quote.
    fn string(&mut self) -> Result<String, Error> {
        let mut text = String::new();
        let mut chars = self.rest.chars();
        loop {
            match chars.next().ok_or(Error("unfinished string"))? {
                '"' => break,
                '\\' => text.push(match chars.next().ok_or(Error("unfinished string"))? {
                    c @ ('"' | '\\' | '/') => c,
                    'b' => '\u{8}',
                    'f' => '\u{c}',
                    'n' => '\n',
                    'r' => '\r',
                    't' => '\t',
                    'u' => unicode(&mut chars)?,
                    _ => return Err(Error("unknown escape")),
                }),
                '\0'..='\x1f' => return Err(Error("control character in a string")),
                c => text.push(c),
            }
        }
        self.rest = chars.as_str();
        Ok(text)
    }
}

/// The character of `\uXXXX`, after the `u`, with a second one for a surrogate pair.
fn unicode(chars: &mut std::str::Chars) -> Result<char, Error> {
    let unit = |chars: &mut std::str::Chars| -> Result<u32, Error> {
        (0..4).try_fold(0, |unit, _| {
            let digit = chars.next().and_then(|c| c.to_digit(16));
            Ok(unit * 16 + digit.ok_or(Error("invalid \\u escape"))?)
        })
    };
    let mut code = unit(chars)?;
    if (0xD800..0xDC00).contains(&code) {
        let second = (chars.next() == Some('\\') && chars.next() == Some('u'))
            .then(|| unit(chars))
            .ok_or(Error("unpaired surrogate"))??;
        if !(0xDC00..0xE000).contains(&second) {
            return Err(Error("unpaired surrogate"));
        }
        code = 0x10000 + ((code - 0xD800) << 10) + (second - 0xDC00);
    }
    char::from_u32(code).ok_or(Error("unpaired surrogate"))
}
