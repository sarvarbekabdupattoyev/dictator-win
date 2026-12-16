//! Line framing for the stdin side of the pipe: `\n`-terminated lines, each at most `max` bytes.
//!
//! A longer line is skipped without ever being held in memory whole, and reading goes on with the next line, so a
//! misbehaving client costs one `bad_request`, never the helper.

use std::io::{self, BufRead};

/// One line read from the pipe, without its `\n` (and without a `\r` before it).
#[derive(Debug, PartialEq, Eq)]
pub enum Line {
    /// The bytes of a line that fits the limit. Not checked for UTF-8 here.
    Data(Vec<u8>),
    /// A line longer than the limit; `len` is how many bytes it had (its `\n` not counted).
    TooLong { len: usize },
}

/// Reads [`Line`]s from a [`BufRead`], holding at most `max` bytes of a line at a time.
#[derive(Debug)]
pub struct LineReader<R> {
    inner: R,
    max: usize,
}

impl<R: BufRead> LineReader<R> {
    pub fn new(inner: R, max: usize) -> Self {
        Self { inner, max }
    }

    /// The next line, or `None` at the end of the input. A last line without `\n` still counts as a line.
    pub fn next_line(&mut self) -> io::Result<Option<Line>> {
        // One byte of slack so a line of exactly `max` bytes still fits when it ends in "\r\n".
        let keep = self.max.saturating_add(1);
        let mut buf = Vec::new();
        let mut len = 0usize; // bytes of this line seen so far, its '\n' not counted
        let mut overflow = false;
        let mut started = false;
        loop {
            let chunk = match self.inner.fill_buf() {
                Ok(chunk) => chunk,
                Err(e) if e.kind() == io::ErrorKind::Interrupted => continue,
                Err(e) => return Err(e),
            };
            if chunk.is_empty() {
                return Ok(started.then(|| finish(buf, len, overflow, self.max)));
            }
            started = true;
            let (part, newline) = match chunk.iter().position(|&b| b == b'\n') {
                Some(i) => (&chunk[..i], true),
                None => (chunk, false),
            };
            let used = part.len() + usize::from(newline);
            len = len.saturating_add(part.len());
            if !overflow {
                if len > keep {
                    overflow = true;
                    buf = Vec::new(); // drop what was held; the rest of this line is skipped
                } else {
                    buf.extend_from_slice(part);
                }
            }
            self.inner.consume(used);
            if newline {
                return Ok(Some(finish(buf, len, overflow, self.max)));
            }
        }
    }
}

fn finish(mut buf: Vec<u8>, len: usize, overflow: bool, max: usize) -> Line {
    if !overflow {
        if buf.last() == Some(&b'\r') {
            buf.pop();
        }
        if buf.len() <= max {
            return Line::Data(buf);
        }
    }
    Line::TooLong { len }
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::io::BufReader;

    /// Reads everything, with a tiny buffer so lines straddle many `fill_buf` chunks.
    fn lines(input: &[u8], max: usize) -> Vec<Line> {
        let mut reader = LineReader::new(BufReader::with_capacity(3, input), max);
        let mut out = Vec::new();
        while let Some(line) = reader.next_line().unwrap() {
            out.push(line);
        }
        out
    }

    fn data(s: &str) -> Line {
        Line::Data(s.as_bytes().to_vec())
    }

    #[test]
    fn splits_on_newline_and_strips_cr() {
        assert_eq!(
            lines(b"one\ntwo\r\n\nthree", 100),
            vec![data("one"), data("two"), data(""), data("three")]
        );
    }

    #[test]
    fn empty_input_has_no_lines() {
        assert_eq!(lines(b"", 100), vec![]);
    }

    #[test]
    fn a_line_of_exactly_max_bytes_fits() {
        assert_eq!(lines(b"abcde\nx\n", 5), vec![data("abcde"), data("x")]);
    }

    #[test]
    fn a_longer_line_is_reported_and_skipped_then_reading_goes_on() {
        assert_eq!(
            lines(b"abcdef\nok\n", 5),
            vec![Line::TooLong { len: 6 }, data("ok")]
        );
    }

    #[test]
    fn a_long_last_line_without_newline_is_still_too_long() {
        assert_eq!(
            lines(b"ok\n0123456789", 4),
            vec![data("ok"), Line::TooLong { len: 10 }]
        );
    }

    #[test]
    fn the_limit_counts_a_trailing_cr_only_when_it_is_not_the_line_end() {
        // "abcde\r\n" is a 5-byte line ending in CRLF: it fits a limit of 5.
        assert_eq!(lines(b"abcde\r\n", 5), vec![data("abcde")]);
    }
}
