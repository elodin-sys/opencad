//! OpenFOAM ASCII objects read as a stream: one pass over the file's bytes, read in blocks, with
//! no copy of the text and no allocation per token.
//!
//! Every byte is hashed as it arrives (the file's SHA-256 and, for a polyMesh object, the
//! aggregate polyMesh digest) and checked for ASCII. Comments are removed with the semantics of
//! the regex pair the reader has always applied to the whole text: every block comment first
//! (`/*` to the next `*/`, unnested; an unterminated `/*` keeps the rest of the text), then the
//! line comments of what remains (`//` to the end of the line), so `a/**/b` is one word and a `/*`
//! inside a line comment still hides its newlines. The `FoamFile` header is found and checked on
//! that comment-free text, and the body comes out as tokens: each of `( ) { } ;` alone, and words
//! between them and whitespace.
//!
//! The token parser defers the "declared count exceeds the remaining object" checks, which need
//! the body's token count, to the end of the object: the first one that fails is the error, ahead
//! of whatever error the parse met after it, and an ASCII failure anywhere in the file is ahead of
//! both. Errors are therefore the ones the whole-text reader gave.

use std::fs::File;
use std::io::{ErrorKind, Read};
use std::path::{Path, PathBuf};

use sha2::{Digest, Sha256};

use crate::poly_mesh::{PolyMeshError, parse_error, scalar};

/// Bytes read from the file at a time.
const READ_BLOCK: usize = 1 << 20;

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
enum Class {
    /// `char::is_whitespace` in ASCII: tab, line feed, vertical tab, form feed, return, space.
    Space,
    /// A token of its own: `( ) { } ;`.
    Punct,
    Slash,
    Word,
}

const CLASSES: [Class; 256] = {
    let mut table = [Class::Word; 256];
    let mut byte = 0;
    while byte < 256 {
        table[byte] = match byte as u8 {
            b'\t' | b'\n' | 0x0b | 0x0c | b'\r' | b' ' => Class::Space,
            b'(' | b')' | b'{' | b'}' | b';' => Class::Punct,
            b'/' => Class::Slash,
            _ => Class::Word,
        };
        byte += 1;
    }
    table
};

#[inline(always)]
fn class(byte: u8) -> Class {
    CLASSES[byte as usize]
}

/// The bytes of one object as they are read, with comments removed on the fly.
pub(crate) struct FoamText<'a> {
    path: PathBuf,
    file: File,
    file_bytes: u64,
    block: usize,
    buf: Vec<u8>,
    pos: usize,
    end: usize,
    exhausted: bool,
    /// `buf` holds the rest of the text after an unterminated `/*`, which no block comment can
    /// start in any more.
    kept: bool,
    /// The text of the block comment being skipped, `/*` included, in case it never ends.
    comment: Vec<u8>,
    digest: Sha256,
    aggregate: Option<&'a mut Sha256>,
    ascii: bool,
    /// A word assembled across a refill or a removed block comment.
    word: Vec<u8>,
}

impl<'a> FoamText<'a> {
    fn with_block(
        path: &Path,
        aggregate: Option<&'a mut Sha256>,
        block: usize,
    ) -> Result<Self, PolyMeshError> {
        let read = |source| PolyMeshError::Read {
            path: path.to_path_buf(),
            source,
        };
        let file = File::open(path).map_err(read)?;
        let file_bytes = file.metadata().map_err(read)?.len();
        Ok(Self {
            path: path.to_path_buf(),
            file,
            file_bytes,
            block: block.max(1),
            buf: Vec::new(),
            pos: 0,
            end: 0,
            exhausted: false,
            kept: false,
            comment: Vec::new(),
            digest: Sha256::new(),
            aggregate,
            ascii: true,
            word: Vec::new(),
        })
    }

    /// At most this many items of `bytes_per_item` bytes fit the file (a reservation bound that a
    /// corrupt count cannot pass).
    pub(crate) fn fit(&self, count: usize, bytes_per_item: u64) -> usize {
        count.min(usize::try_from(self.file_bytes / bytes_per_item.max(1)).unwrap_or(usize::MAX))
    }

    /// Read the next block after the unread bytes; false once nothing is left to read.
    fn fill(&mut self) -> Result<bool, PolyMeshError> {
        if self.exhausted {
            return Ok(self.pos < self.end);
        }
        if self.pos > 0 {
            self.buf.copy_within(self.pos..self.end, 0);
            self.end -= self.pos;
            self.pos = 0;
        }
        if self.buf.len() < self.end + self.block {
            self.buf.resize(self.end + self.block, 0);
        }
        let count = loop {
            match self.file.read(&mut self.buf[self.end..]) {
                Ok(count) => break count,
                Err(error) if error.kind() == ErrorKind::Interrupted => {}
                Err(source) => {
                    return Err(PolyMeshError::Read {
                        path: self.path.clone(),
                        source,
                    });
                }
            }
        };
        let fresh = &self.buf[self.end..self.end + count];
        self.digest.update(fresh);
        if let Some(aggregate) = self.aggregate.as_deref_mut() {
            aggregate.update(fresh);
        }
        self.ascii &= fresh.is_ascii();
        self.end += count;
        if count == 0 {
            self.exhausted = true;
        }
        Ok(self.pos < self.end)
    }

    /// The byte `offset` after the read position, reading on as needed.
    #[inline]
    fn byte_at(&mut self, offset: usize) -> Result<Option<u8>, PolyMeshError> {
        while self.pos + offset >= self.end {
            let before = self.end - self.pos;
            if !self.fill()? || self.end - self.pos == before {
                return Ok(None);
            }
        }
        Ok(Some(self.buf[self.pos + offset]))
    }

    /// Whether a block comment starts at the read position.
    #[inline]
    fn at_block_comment(&mut self) -> Result<bool, PolyMeshError> {
        Ok(!self.kept && self.byte_at(0)? == Some(b'/') && self.byte_at(1)? == Some(b'*'))
    }

    /// Skip the block comment at the read position through its `*/`. Without one, the rest of
    /// the file is text again, `/*` included, and no block comment can start in it.
    fn skip_block_comment(&mut self) -> Result<(), PolyMeshError> {
        self.comment.clear();
        self.comment.extend_from_slice(b"/*");
        self.pos += 2;
        let mut star = false;
        loop {
            if self.pos == self.end && !self.fill()? {
                break;
            }
            let window = &self.buf[self.pos..self.end];
            for (offset, &byte) in window.iter().enumerate() {
                if star && byte == b'/' {
                    self.pos += offset + 1;
                    self.comment.clear();
                    return Ok(());
                }
                star = byte == b'*';
            }
            self.comment.extend_from_slice(window);
            self.pos = self.end;
        }
        self.buf = std::mem::take(&mut self.comment);
        self.pos = 0;
        self.end = self.buf.len();
        self.kept = true;
        Ok(())
    }

    /// The next byte of the text without block comments, not consumed.
    fn peek_uncommented(&mut self) -> Result<Option<u8>, PolyMeshError> {
        while self.at_block_comment()? {
            self.skip_block_comment()?;
        }
        self.byte_at(0)
    }

    /// After a `//` of the block-comment-free text: skip to its newline (kept) or the end.
    fn skip_line_comment(&mut self) -> Result<(), PolyMeshError> {
        loop {
            match self.peek_uncommented()? {
                None | Some(b'\n') => return Ok(()),
                Some(_) => self.pos += 1,
            }
        }
    }

    /// At a `/` that is not a block comment's: consume it and tell whether it opens a line
    /// comment (then skipped too).
    fn slash(&mut self) -> Result<bool, PolyMeshError> {
        self.pos += 1;
        if self.peek_uncommented()? == Some(b'/') {
            self.pos += 1;
            self.skip_line_comment()?;
            return Ok(true);
        }
        Ok(false)
    }

    /// The next byte of the comment-free text.
    fn byte(&mut self) -> Result<Option<u8>, PolyMeshError> {
        loop {
            let Some(byte) = self.byte_at(0)? else {
                return Ok(None);
            };
            if byte != b'/' {
                self.pos += 1;
                return Ok(Some(byte));
            }
            if self.at_block_comment()? {
                self.skip_block_comment()?;
            } else if !self.slash()? {
                return Ok(Some(b'/'));
            }
        }
    }

    /// Read through the `FoamFile` header: the first `FoamFile` of the comment-free text, the
    /// first `{` after it and its matching `}`; its `format` must be `ascii`.
    pub(crate) fn header(&mut self) -> Result<(), PolyMeshError> {
        let mut text = Vec::new();
        loop {
            let byte = self
                .byte()?
                .ok_or_else(|| parse_error(&self.path, "missing FoamFile header"))?;
            text.push(byte);
            if text.ends_with(b"FoamFile") {
                break;
            }
        }
        loop {
            let byte = self
                .byte()?
                .ok_or_else(|| parse_error(&self.path, "missing FoamFile opening brace"))?;
            text.push(byte);
            if byte == b'{' {
                break;
            }
        }
        let mut depth = 1_usize;
        while depth > 0 {
            let byte = self
                .byte()?
                .ok_or_else(|| parse_error(&self.path, "unterminated FoamFile header"))?;
            text.push(byte);
            match byte {
                b'{' => depth += 1,
                b'}' => depth -= 1,
                _ => {}
            }
        }
        let text = String::from_utf8_lossy(&text);
        if scalar(&text, "format").as_deref() != Some("ascii") {
            return Err(parse_error(&self.path, "FoamFile format must be ascii"));
        }
        Ok(())
    }

    /// The next token of the body, valid until the next call.
    pub(crate) fn token(&mut self) -> Result<Option<&[u8]>, PolyMeshError> {
        self.word.clear();
        let mut in_word = false;
        loop {
            if self.pos == self.end && !self.fill()? {
                return Ok(in_word.then_some(self.word.as_slice()));
            }
            let byte = self.buf[self.pos];
            match class(byte) {
                Class::Space => {
                    self.pos += 1;
                    if in_word {
                        return Ok(Some(self.word.as_slice()));
                    }
                }
                Class::Punct => {
                    if in_word {
                        return Ok(Some(self.word.as_slice()));
                    }
                    self.pos += 1;
                    return Ok(Some(&self.buf[self.pos - 1..self.pos]));
                }
                Class::Slash => {
                    if self.at_block_comment()? {
                        self.skip_block_comment()?;
                    } else if self.slash()? {
                        if in_word {
                            return Ok(Some(self.word.as_slice()));
                        }
                    } else {
                        self.word.push(b'/');
                        in_word = true;
                    }
                }
                Class::Word => {
                    let start = self.pos;
                    let mut stop = start + 1;
                    while stop < self.end && class(self.buf[stop]) == Class::Word {
                        stop += 1;
                    }
                    self.pos = stop;
                    if !in_word
                        && stop < self.end
                        && matches!(class(self.buf[stop]), Class::Space | Class::Punct)
                    {
                        return Ok(Some(&self.buf[start..stop]));
                    }
                    self.word.extend_from_slice(&self.buf[start..stop]);
                    in_word = true;
                }
            }
        }
    }

    /// Tokenize the rest of the file, counting its tokens (every byte is then hashed and checked).
    fn drain(&mut self) -> Result<usize, PolyMeshError> {
        let mut count = 0;
        while self.token()?.is_some() {
            count += 1;
        }
        Ok(count)
    }

    /// The file's SHA-256, once it has been read to its end.
    fn sha256(self) -> String {
        debug_assert!(self.exhausted);
        hex::encode(self.digest.finalize())
    }
}

/// A "declared count exceeds the remaining object" check, judged when the token count is known.
#[derive(Debug, Clone, Copy)]
struct Check {
    index: usize,
    minimum: usize,
    description: &'static str,
    local: bool,
}

/// The token parser over one object.
pub(crate) struct Tokens<'a> {
    path: PathBuf,
    text: FoamText<'a>,
    /// Tokens consumed so far.
    index: usize,
    peeked: bool,
    peek: Vec<u8>,
    checks: Vec<Check>,
}

fn end_of_object(path: &Path, index: usize) -> PolyMeshError {
    parse_error(
        path,
        if index == 0 {
            "empty OpenFOAM object"
        } else {
            "unexpected end of object"
        },
    )
}

impl<'a> Tokens<'a> {
    pub(crate) fn path(&self) -> &Path {
        &self.path
    }

    pub(crate) fn fit(&self, count: usize, bytes_per_item: u64) -> usize {
        self.text.fit(count, bytes_per_item)
    }

    /// The next token and the object's path (for its error message).
    fn take(&mut self) -> Result<(&Path, &[u8]), PolyMeshError> {
        if self.peeked {
            self.peeked = false;
            self.index += 1;
            return Ok((&self.path, &self.peek));
        }
        match self.text.token()? {
            Some(token) => {
                self.index += 1;
                Ok((&self.path, token))
            }
            None => Err(end_of_object(&self.path, self.index)),
        }
    }

    pub(crate) fn next(&mut self) -> Result<&[u8], PolyMeshError> {
        self.take().map(|(_, token)| token)
    }

    pub(crate) fn peek(&mut self) -> Result<Option<&[u8]>, PolyMeshError> {
        if !self.peeked {
            match self.text.token()? {
                Some(token) => {
                    self.peek.clear();
                    self.peek.extend_from_slice(token);
                    self.peeked = true;
                }
                None if self.index == 0 => return Err(end_of_object(&self.path, 0)),
                None => return Ok(None),
            }
        }
        Ok(Some(&self.peek))
    }

    pub(crate) fn expect(&mut self, expected: &str) -> Result<(), PolyMeshError> {
        let (path, actual) = self.take()?;
        if actual == expected.as_bytes() {
            return Ok(());
        }
        let message = format!(
            "expected {expected:?}, got {:?}",
            String::from_utf8_lossy(actual)
        );
        Err(parse_error(path, message))
    }

    pub(crate) fn usize(&mut self) -> Result<usize, PolyMeshError> {
        let (path, value) = self.take()?;
        match std::str::from_utf8(value)
            .ok()
            .and_then(|text| text.parse().ok())
        {
            Some(parsed) => Ok(parsed),
            None => {
                let message = format!("invalid label {:?}", String::from_utf8_lossy(value));
                Err(parse_error(path, message))
            }
        }
    }

    pub(crate) fn f64(&mut self) -> Result<f64, PolyMeshError> {
        let (path, value) = self.take()?;
        let Some(parsed) = std::str::from_utf8(value)
            .ok()
            .and_then(|text| text.parse::<f64>().ok())
        else {
            let message = format!("invalid scalar {:?}", String::from_utf8_lossy(value));
            return Err(parse_error(path, message));
        };
        if !parsed.is_finite() {
            let message = format!("non-finite scalar {:?}", String::from_utf8_lossy(value));
            return Err(parse_error(path, message));
        }
        Ok(parsed)
    }

    /// That `minimum` tokens remain, judged at the end of the object. A local check (one per face
    /// or zone list) replaces the previous local one: a later check is only recorded once the
    /// earlier item parsed, which consumed what it declared.
    pub(crate) fn ensure_available(
        &mut self,
        minimum: usize,
        description: &'static str,
        local: bool,
    ) {
        let check = Check {
            index: self.index,
            minimum,
            description,
            local,
        };
        match self.checks.last_mut() {
            Some(last) if local && last.local => *last = check,
            _ => self.checks.push(check),
        }
    }

    pub(crate) fn finish(&mut self) -> Result<(), PolyMeshError> {
        while self.peek()? == Some(b";".as_slice()) {
            self.next()?;
        }
        let message = match self.peek()? {
            Some(value) => format!(
                "unexpected trailing token {:?}",
                String::from_utf8_lossy(value)
            ),
            None => return Ok(()),
        };
        Err(parse_error(&self.path, message))
    }

    /// Read the rest of the file and give the parse's outcome with the whole-text reader's error
    /// precedence (a read error, then ASCII, then the first failing count check, then the parse's
    /// own error); with the file's SHA-256 on success.
    fn conclude<T>(
        mut self,
        result: Result<T, PolyMeshError>,
    ) -> Result<(T, String), PolyMeshError> {
        if let Err(error @ PolyMeshError::Read { .. }) = result {
            return Err(error);
        }
        let remaining = self.text.drain()?;
        if !self.text.ascii {
            return Err(parse_error(&self.path, "OpenFOAM objects must be ASCII"));
        }
        let total = self.index + usize::from(self.peeked) + remaining;
        if let Some(check) = self
            .checks
            .iter()
            .find(|check| total.saturating_sub(check.index) < check.minimum)
        {
            return Err(parse_error(
                &self.path,
                format!(
                    "declared {} exceeds the remaining object",
                    check.description
                ),
            ));
        }
        let value = result?;
        Ok((value, self.text.sha256()))
    }
}

#[cfg(test)]
thread_local! {
    /// The read size of this thread's objects, so tests put block boundaries everywhere.
    pub(crate) static TEST_BLOCK: std::cell::Cell<usize> = const { std::cell::Cell::new(READ_BLOCK) };
}

/// Parse the object at `path` with `body`, which reads the tokens after the header; its value and
/// the file's SHA-256, with every byte also fed to `aggregate`.
pub(crate) fn parse_object<T>(
    path: &Path,
    aggregate: Option<&mut Sha256>,
    body: impl FnOnce(&mut Tokens<'_>) -> Result<T, PolyMeshError>,
) -> Result<(T, String), PolyMeshError> {
    #[cfg(test)]
    let block = TEST_BLOCK.with(std::cell::Cell::get);
    #[cfg(not(test))]
    let block = READ_BLOCK;
    parse_object_in_blocks(path, aggregate, block, body)
}

fn parse_object_in_blocks<T>(
    path: &Path,
    aggregate: Option<&mut Sha256>,
    block: usize,
    body: impl FnOnce(&mut Tokens<'_>) -> Result<T, PolyMeshError>,
) -> Result<(T, String), PolyMeshError> {
    let text = FoamText::with_block(path, aggregate, block)?;
    let mut tokens = Tokens {
        path: path.to_path_buf(),
        text,
        index: 0,
        peeked: false,
        peek: Vec::new(),
        checks: Vec::new(),
    };
    let result = tokens.text.header().and_then(|()| body(&mut tokens));
    tokens.conclude(result)
}

/// The SHA-256 of the file at `path`, its bytes also fed to `aggregate`, read in blocks.
pub(crate) fn hash_file(path: &Path, aggregate: &mut Sha256) -> Result<String, PolyMeshError> {
    let read = |source| PolyMeshError::Read {
        path: path.to_path_buf(),
        source,
    };
    let mut file = File::open(path).map_err(read)?;
    let mut digest = Sha256::new();
    let mut block = vec![0_u8; READ_BLOCK];
    loop {
        let count = match file.read(&mut block) {
            Ok(0) => break,
            Ok(count) => count,
            Err(error) if error.kind() == ErrorKind::Interrupted => continue,
            Err(source) => return Err(read(source)),
        };
        digest.update(&block[..count]);
        aggregate.update(&block[..count]);
    }
    Ok(hex::encode(digest.finalize()))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn the_whitespace_class_is_char_is_whitespace_on_ascii() {
        for byte in 0_u8..=127 {
            assert_eq!(
                class(byte) == Class::Space,
                char::from(byte).is_whitespace(),
                "{byte:#04x}"
            );
        }
    }
}
