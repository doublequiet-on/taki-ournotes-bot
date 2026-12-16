use std::slice;

const NULL: i64 = -1;

struct ScoreRow<'a>(&'a [u8]);

impl ScoreRow<'_> {
    fn space(&mut self) {
        while let [b' ' | b'\n' | b'\r' | b'\t', rest @ ..] = self.0 {
            self.0 = rest;
        }
    }

    fn token(&mut self, byte: u8) -> bool {
        self.space();
        if self.0.first() != Some(&byte) {
            return false;
        }
        self.0 = &self.0[1..];
        true
    }

    fn value(&mut self) -> Option<i64> {
        self.space();
        if let Some(rest) = self.0.strip_prefix(b"null") {
            self.0 = rest;
            return Some(NULL);
        }
        let mut bytes = self.0.iter().copied();
        let first = bytes.next()?.checked_sub(b'0').filter(|digit| *digit < 10)?;
        let mut number = i64::from(first);
        let mut count = 1;
        for digit in bytes.take_while(u8::is_ascii_digit) {
            number = number.checked_mul(10)?.checked_add(i64::from(digit - b'0'))?;
            count += 1;
        }
        if first == 0 && count > 1 {
            return None;
        }
        self.0 = &self.0[count..];
        Some(number)
    }

    fn project(mut self, ranks: &[(u32, usize)], out: &mut [i64]) -> bool {
        out.fill(NULL);
        if !self.token(b'[') {
            return false;
        }
        if !self.token(b']') {
            let mut rank = 0;
            let mut wanted = ranks.iter().copied().peekable();
            loop {
                let Some(value) = self.value() else {
                    return false;
                };
                rank += 1;
                while let Some(&(position, slot)) = wanted.peek() {
                    if position != rank {
                        break;
                    }
                    out[slot] = value;
                    wanted.next();
                }
                if self.token(b']') {
                    break;
                }
                if rank == 100 || !self.token(b',') {
                    return false;
                }
            }
        }
        self.space();
        self.0.is_empty()
    }
}

/// The input holds `rows` NUL-delimited JSON arrays, without a final delimiter.
/// False discards the batch.
///
/// # Safety
/// The input and rank pointers must be readable for their stated lengths.
/// The output pointer must be writable for rows * rank_count scores and
/// must not alias either input. All pointers must be valid for the call.
#[no_mangle]
pub unsafe extern "C" fn taki_cutoff_project_v1(
    input: *const u8,
    length: usize,
    rows: usize,
    ranks: *const u32,
    rank_count: usize,
    output: *mut i64,
) -> bool {
    if input.is_null()
        || length == 0
        || length > 2_000_000
        || rows == 0
        || rows > 512
        || ranks.is_null()
        || rank_count == 0
        || rank_count > 32
        || output.is_null()
    {
        return false;
    }
    let positions = unsafe { slice::from_raw_parts(ranks, rank_count) };
    let mut sorted = [(0, 0); 32];
    let ranks = &mut sorted[..rank_count];
    for (slot, &rank) in positions.iter().enumerate() {
        if rank == 0 {
            return false;
        }
        ranks[slot] = (rank, slot);
    }
    ranks.sort_unstable();
    let mut source = unsafe { slice::from_raw_parts(input, length) }.split(|byte| *byte == 0);
    let scores = unsafe { slice::from_raw_parts_mut(output, rows * rank_count) };
    for out in scores.chunks_mut(rank_count) {
        let Some(row) = source.next() else {
            return false;
        };
        if !ScoreRow(row).project(ranks, out) {
            return false;
        }
    }
    source.next().is_none()
}

#[cfg(test)]
mod tests {
    use super::ScoreRow;

    #[test]
    fn kept_null_zero_and_nonmonotonic_ranks() {
        let mut out = [0; 5];
        assert!(ScoreRow(b"[0,null,17]").project(
            &[(1, 1), (2, 4), (3, 0), (3, 2), (100, 3)],
            &mut out,
        ));
        assert_eq!(out, [17, 0, 17, -1, -1]);
    }

    #[test]
    fn checks_the_entire_row_and_keeps_the_hundredth_rank() {
        let mut row = (1..=100)
            .map(|score| score.to_string())
            .collect::<Vec<_>>()
            .join(",");
        let mut out = [0; 2];
        assert!(ScoreRow(format!("[{row}]").as_bytes()).project(&[(100, 0), (101, 1)], &mut out));
        assert_eq!(out, [100, -1]);
        row.push_str(",101");
        assert!(!ScoreRow(format!("[{row}]").as_bytes()).project(&[(1, 0)], &mut out[..1]));
    }

    #[test]
    fn rejects_invalid_or_noninteger_json() {
        for input in [
            "[1,]",
            "[0]x",
            "[01]",
            "[true]",
            "[-0]",
            "[1.0]",
            "[9223372036854775808]",
            "[0\x0b,1]",
            "[0\x0c,1]",
            "[nu ll]",
        ] {
            assert!(!ScoreRow(input.as_bytes()).project(&[(1, 0)], &mut [0]), "{input:?}");
        }
    }
}
