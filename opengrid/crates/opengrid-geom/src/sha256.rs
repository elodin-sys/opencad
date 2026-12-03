//! SHA-256 on the CPU's SHA-2 instructions where it has them (aarch64 `sha2`), else the `sha2`
//! crate's portable code: the same digests, for the bulk hashes (mesh arrays, written files).

/// An incremental SHA-256 with the shape of `sha2::Sha256` (`new`, `update`, `finalize`).
#[derive(Clone)]
pub struct Sha256(Inner);

#[derive(Clone)]
enum Inner {
    #[cfg(target_arch = "aarch64")]
    Arm(Blocks),
    Portable(sha2::Sha256),
}

impl Default for Sha256 {
    fn default() -> Self {
        Self::new()
    }
}

impl Sha256 {
    pub fn new() -> Self {
        #[cfg(target_arch = "aarch64")]
        if std::arch::is_aarch64_feature_detected!("sha2") {
            return Self(Inner::Arm(Blocks::new()));
        }
        Self(Inner::Portable(sha2::Digest::new()))
    }

    pub fn update(&mut self, data: impl AsRef<[u8]>) {
        match &mut self.0 {
            #[cfg(target_arch = "aarch64")]
            Inner::Arm(blocks) => blocks.update(data.as_ref()),
            Inner::Portable(digest) => sha2::Digest::update(digest, data),
        }
    }

    pub fn finalize(self) -> [u8; 32] {
        match self.0 {
            #[cfg(target_arch = "aarch64")]
            Inner::Arm(blocks) => blocks.finalize(),
            Inner::Portable(digest) => sha2::Digest::finalize(digest).into(),
        }
    }
}

impl std::io::Write for Sha256 {
    fn write(&mut self, data: &[u8]) -> std::io::Result<usize> {
        self.update(data);
        Ok(data.len())
    }

    fn flush(&mut self) -> std::io::Result<()> {
        Ok(())
    }
}

/// FIPS 180-4's message schedule: the state, the partial block and the message length.
#[cfg(target_arch = "aarch64")]
#[derive(Clone)]
struct Blocks {
    state: [u32; 8],
    block: [u8; 64],
    filled: usize,
    length: u64,
}

#[cfg(target_arch = "aarch64")]
impl Blocks {
    fn new() -> Self {
        Self {
            state: [
                0x6a09e667, 0xbb67ae85, 0x3c6ef372, 0xa54ff53a, 0x510e527f, 0x9b05688c, 0x1f83d9ab,
                0x5be0cd19,
            ],
            block: [0; 64],
            filled: 0,
            length: 0,
        }
    }

    fn update(&mut self, mut data: &[u8]) {
        self.length = self.length.wrapping_add(data.len() as u64);
        if self.filled > 0 {
            let take = (64 - self.filled).min(data.len());
            self.block[self.filled..self.filled + take].copy_from_slice(&data[..take]);
            self.filled += take;
            data = &data[take..];
            if self.filled < 64 {
                return;
            }
            let block = self.block;
            self.compress(&[block]);
            self.filled = 0;
        }
        let (blocks, rest) = data.as_chunks::<64>();
        self.compress(blocks);
        self.block[..rest.len()].copy_from_slice(rest);
        self.filled = rest.len();
    }

    fn finalize(mut self) -> [u8; 32] {
        let bits = self.length.wrapping_mul(8);
        let mut tail = [0u8; 128];
        tail[..self.filled].copy_from_slice(&self.block[..self.filled]);
        tail[self.filled] = 0x80;
        let end = if self.filled < 56 { 64 } else { 128 };
        tail[end - 8..end].copy_from_slice(&bits.to_be_bytes());
        let (blocks, _) = tail[..end].as_chunks::<64>();
        self.compress(blocks);
        let mut out = [0u8; 32];
        for (chunk, word) in out.as_chunks_mut::<4>().0.iter_mut().zip(self.state) {
            *chunk = word.to_be_bytes();
        }
        out
    }

    fn compress(&mut self, blocks: &[[u8; 64]]) {
        if !blocks.is_empty() {
            // SAFETY: a `Blocks` exists only where `Sha256::new` detected the `sha2` feature.
            unsafe { compress(&mut self.state, blocks) }
        }
    }
}

#[cfg(target_arch = "aarch64")]
const K32: [u32; 64] = [
    0x428a2f98, 0x71374491, 0xb5c0fbcf, 0xe9b5dba5, 0x3956c25b, 0x59f111f1, 0x923f82a4, 0xab1c5ed5,
    0xd807aa98, 0x12835b01, 0x243185be, 0x550c7dc3, 0x72be5d74, 0x80deb1fe, 0x9bdc06a7, 0xc19bf174,
    0xe49b69c1, 0xefbe4786, 0x0fc19dc6, 0x240ca1cc, 0x2de92c6f, 0x4a7484aa, 0x5cb0a9dc, 0x76f988da,
    0x983e5152, 0xa831c66d, 0xb00327c8, 0xbf597fc7, 0xc6e00bf3, 0xd5a79147, 0x06ca6351, 0x14292967,
    0x27b70a85, 0x2e1b2138, 0x4d2c6dfc, 0x53380d13, 0x650a7354, 0x766a0abb, 0x81c2c92e, 0x92722c85,
    0xa2bfe8a1, 0xa81a664b, 0xc24b8b70, 0xc76c51a3, 0xd192e819, 0xd6990624, 0xf40e3585, 0x106aa070,
    0x19a4c116, 0x1e376c08, 0x2748774c, 0x34b0bcb5, 0x391c0cb3, 0x4ed8aa4a, 0x5b9cca4f, 0x682e6ff3,
    0x748f82ee, 0x78a5636f, 0x84c87814, 0x8cc70208, 0x90befffa, 0xa4506ceb, 0xbef9a3f7, 0xc67178f2,
];

/// The compression function over `blocks` on the SHA-2 instructions (the `sha2` crate's aarch64
/// backend, on the standard intrinsics).
#[cfg(target_arch = "aarch64")]
#[target_feature(enable = "sha2")]
unsafe fn compress(state: &mut [u32; 8], blocks: &[[u8; 64]]) {
    use std::arch::aarch64::*;
    // SAFETY: every load and store reads or writes within `state`, `block` or `K32`.
    unsafe {
        let mut abcd = vld1q_u32(state[0..4].as_ptr());
        let mut efgh = vld1q_u32(state[4..8].as_ptr());
        for block in blocks {
            let (abcd_orig, efgh_orig) = (abcd, efgh);
            let mut s0 = vreinterpretq_u32_u8(vrev32q_u8(vld1q_u8(block[0..16].as_ptr())));
            let mut s1 = vreinterpretq_u32_u8(vrev32q_u8(vld1q_u8(block[16..32].as_ptr())));
            let mut s2 = vreinterpretq_u32_u8(vrev32q_u8(vld1q_u8(block[32..48].as_ptr())));
            let mut s3 = vreinterpretq_u32_u8(vrev32q_u8(vld1q_u8(block[48..64].as_ptr())));
            macro_rules! rounds {
                ($w:expr, $t:expr) => {
                    let wk = vaddq_u32($w, vld1q_u32(K32[$t..$t + 4].as_ptr()));
                    let previous = abcd;
                    abcd = vsha256hq_u32(previous, efgh, wk);
                    efgh = vsha256h2q_u32(efgh, previous, wk);
                };
            }
            rounds!(s0, 0);
            rounds!(s1, 4);
            rounds!(s2, 8);
            rounds!(s3, 12);
            for t in (16..64).step_by(16) {
                s0 = vsha256su1q_u32(vsha256su0q_u32(s0, s1), s2, s3);
                rounds!(s0, t);
                s1 = vsha256su1q_u32(vsha256su0q_u32(s1, s2), s3, s0);
                rounds!(s1, t + 4);
                s2 = vsha256su1q_u32(vsha256su0q_u32(s2, s3), s0, s1);
                rounds!(s2, t + 8);
                s3 = vsha256su1q_u32(vsha256su0q_u32(s3, s0), s1, s2);
                rounds!(s3, t + 12);
            }
            abcd = vaddq_u32(abcd, abcd_orig);
            efgh = vaddq_u32(efgh, efgh_orig);
        }
        vst1q_u32(state[0..4].as_mut_ptr(), abcd);
        vst1q_u32(state[4..8].as_mut_ptr(), efgh);
    }
}

#[cfg(test)]
mod tests {
    use super::Sha256;
    use sha2::Digest;

    fn reference(data: &[u8]) -> [u8; 32] {
        sha2::Sha256::digest(data).into()
    }

    fn bytes(n: usize, seed: u64) -> Vec<u8> {
        let mut x = seed.wrapping_mul(0x9e3779b97f4a7c15) | 1;
        (0..n)
            .map(|_| {
                x ^= x << 13;
                x ^= x >> 7;
                x ^= x << 17;
                (x >> 24) as u8
            })
            .collect()
    }

    #[test]
    fn digests_are_sha2s_at_every_length_and_split() {
        for n in (0..=1100).chain([4095, 4096, 4097, 65_536, 1 << 20, (1 << 20) + 37]) {
            let data = bytes(n, n as u64 + 1);
            let mut one = Sha256::new();
            one.update(&data);
            assert_eq!(one.finalize(), reference(&data), "length {n}");
            for split in [1, 3, 8, 63, 64, 65, 1000] {
                let mut pieces = Sha256::new();
                for piece in data.chunks(split) {
                    pieces.update(piece);
                }
                assert_eq!(
                    pieces.finalize(),
                    reference(&data),
                    "length {n} in {split}s"
                );
            }
        }
        assert_eq!(
            hex::encode(Sha256::new().finalize()),
            "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855"
        );
        let mut abc = Sha256::new();
        abc.update(b"abc");
        assert_eq!(
            hex::encode(abc.finalize()),
            "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad"
        );
    }

    #[test]
    fn the_portable_path_is_sha2s() {
        let data = bytes(5000, 7);
        let mut portable = Sha256(super::Inner::Portable(sha2::Sha256::new()));
        portable.update(&data);
        assert_eq!(portable.finalize(), reference(&data));
    }
}
