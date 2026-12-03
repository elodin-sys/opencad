//! NumPy `.npy` arrays (format 1.0, little-endian, C order): the bulk sidecars of a stored row mesh,
//! readable by `numpy.load` without OpenGrid.

use std::fs::File;
use std::io::{BufReader, BufWriter, Read, Write};
use std::path::Path;

use sha2::{Digest, Sha256};

use crate::MeshIoError;

const MAGIC: &[u8; 6] = b"\x93NUMPY";
/// Header plus preamble length is a multiple of this (NumPy's alignment).
const ALIGNMENT: usize = 64;

fn invalid(path: &Path, message: impl std::fmt::Display) -> MeshIoError {
    MeshIoError::Invalid(format!("{}: {message}", path.display()))
}

fn write_error(path: &Path) -> impl Fn(std::io::Error) -> MeshIoError + '_ {
    move |source| MeshIoError::Write {
        path: path.to_path_buf(),
        source,
    }
}

fn header(descr: &str, shape: &[usize]) -> Vec<u8> {
    let dims = match shape {
        [single] => format!("{single},"),
        _ => shape
            .iter()
            .map(usize::to_string)
            .collect::<Vec<_>>()
            .join(", "),
    };
    let mut text = format!("{{'descr': '{descr}', 'fortran_order': False, 'shape': ({dims}), }}");
    let unpadded = MAGIC.len() + 4 + text.len() + 1;
    text.push_str(&" ".repeat((ALIGNMENT - unpadded % ALIGNMENT) % ALIGNMENT));
    text.push('\n');
    let mut bytes = Vec::with_capacity(MAGIC.len() + 4 + text.len());
    bytes.extend_from_slice(MAGIC);
    bytes.extend_from_slice(&[1, 0]);
    bytes.extend_from_slice(&(text.len() as u16).to_le_bytes());
    bytes.extend_from_slice(text.as_bytes());
    bytes
}

/// Write `values` (`8 ×` the product of `shape` bytes, already little-endian) as a `.npy` of
/// `descr`; returns the SHA-256 of the data bytes.
fn write_raw(
    path: &Path,
    descr: &str,
    shape: &[usize],
    values: impl Iterator<Item = [u8; 8]>,
) -> Result<String, MeshIoError> {
    if let Some(parent) = path.parent() {
        std::fs::create_dir_all(parent).map_err(write_error(parent))?;
    }
    let mut file = BufWriter::new(File::create(path).map_err(write_error(path))?);
    file.write_all(&header(descr, shape))
        .map_err(write_error(path))?;
    let mut digest = Sha256::new();
    let mut count = 0;
    for bytes in values {
        digest.update(bytes);
        file.write_all(&bytes).map_err(write_error(path))?;
        count += 1;
    }
    file.flush().map_err(write_error(path))?;
    if count != shape.iter().product::<usize>() {
        return Err(invalid(path, "value count does not match the shape"));
    }
    Ok(hex::encode(digest.finalize()))
}

pub fn write_npy_f64(
    path: &Path,
    shape: &[usize],
    values: impl Iterator<Item = f64>,
) -> Result<String, MeshIoError> {
    write_raw(path, "<f8", shape, values.map(f64::to_le_bytes))
}

pub fn write_npy_i64(
    path: &Path,
    shape: &[usize],
    values: impl Iterator<Item = i64>,
) -> Result<String, MeshIoError> {
    write_raw(path, "<i8", shape, values.map(i64::to_le_bytes))
}

pub fn write_npy_u64(
    path: &Path,
    shape: &[usize],
    values: impl Iterator<Item = u64>,
) -> Result<String, MeshIoError> {
    write_raw(path, "<u8", shape, values.map(u64::to_le_bytes))
}

/// An array as read: its shape, its values and the SHA-256 of its data bytes.
pub type NpyArray<T> = (Vec<usize>, Vec<T>, String);

/// The shape, the 8-byte values and the SHA-256 of the data bytes of a `.npy` of `descr`.
fn read_raw(path: &Path, descr: &str) -> Result<NpyArray<[u8; 8]>, MeshIoError> {
    let read_error = |source| MeshIoError::Read {
        path: path.to_path_buf(),
        source,
    };
    let mut file = BufReader::new(File::open(path).map_err(read_error)?);
    let mut preamble = [0_u8; 10];
    file.read_exact(&mut preamble).map_err(read_error)?;
    if &preamble[..6] != MAGIC || preamble[6] != 1 {
        return Err(invalid(path, "not a version-1 .npy file"));
    }
    let length = u16::from_le_bytes([preamble[8], preamble[9]]) as usize;
    let mut text = vec![0_u8; length];
    file.read_exact(&mut text).map_err(read_error)?;
    let text = String::from_utf8(text).map_err(|_| invalid(path, "header is not ASCII"))?;
    if !text.contains(&format!("'descr': '{descr}'")) || !text.contains("'fortran_order': False") {
        return Err(invalid(
            path,
            format!("expected a C-order {descr} array: {text}"),
        ));
    }
    let shape: Vec<usize> = text
        .split("'shape': (")
        .nth(1)
        .and_then(|rest| rest.split(')').next())
        .ok_or_else(|| invalid(path, "no shape"))?
        .split(',')
        .map(str::trim)
        .filter(|part| !part.is_empty())
        .map(|part| part.parse().map_err(|_| invalid(path, "invalid shape")))
        .collect::<Result<_, _>>()?;
    let count = shape.iter().product::<usize>();
    let mut data = vec![0_u8; 8 * count];
    file.read_exact(&mut data).map_err(read_error)?;
    let mut rest = [0_u8; 1];
    if file.read(&mut rest).map_err(read_error)? != 0 {
        return Err(invalid(path, "trailing bytes after the data"));
    }
    let sha256 = hex::encode(Sha256::digest(&data));
    let (chunks, _) = data.as_chunks::<8>();
    Ok((shape, chunks.to_vec(), sha256))
}

pub fn read_npy_f64(path: &Path) -> Result<NpyArray<f64>, MeshIoError> {
    let (shape, raw, sha256) = read_raw(path, "<f8")?;
    Ok((
        shape,
        raw.into_iter().map(f64::from_le_bytes).collect(),
        sha256,
    ))
}

pub fn read_npy_i64(path: &Path) -> Result<NpyArray<i64>, MeshIoError> {
    let (shape, raw, sha256) = read_raw(path, "<i8")?;
    Ok((
        shape,
        raw.into_iter().map(i64::from_le_bytes).collect(),
        sha256,
    ))
}

pub fn read_npy_u64(path: &Path) -> Result<NpyArray<u64>, MeshIoError> {
    let (shape, raw, sha256) = read_raw(path, "<u8")?;
    Ok((
        shape,
        raw.into_iter().map(u64::from_le_bytes).collect(),
        sha256,
    ))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn arrays_round_trip_with_numpy_headers_and_data_hashes() {
        let directory = tempfile::tempdir().unwrap();
        let path = directory.path().join("points.npy");
        let values = [0.0, -1.5, 2.25e-7, 3.0, 4.0, f64::MIN_POSITIVE];
        let written = write_npy_f64(&path, &[2, 3], values.iter().copied()).unwrap();
        let bytes = std::fs::read(&path).unwrap();
        assert_eq!(&bytes[..6], MAGIC);
        let length = u16::from_le_bytes([bytes[8], bytes[9]]) as usize;
        assert_eq!((10 + length) % ALIGNMENT, 0);
        assert!(
            std::str::from_utf8(&bytes[10..10 + length])
                .unwrap()
                .starts_with("{'descr': '<f8', 'fortran_order': False, 'shape': (2, 3), }")
        );
        let (shape, read, sha256) = read_npy_f64(&path).unwrap();
        assert_eq!(
            (shape, read, sha256.clone()),
            (vec![2, 3], values.to_vec(), written)
        );
        let labels = directory.path().join("cells.npy");
        write_npy_i64(&labels, &[3], [7_i64, 0, 9].into_iter()).unwrap();
        assert_eq!(read_npy_i64(&labels).unwrap().1, vec![7, 0, 9]);
        assert!(read_npy_f64(&labels).is_err());
        let set = directory.path().join("set.npy");
        let data = write_npy_u64(&set, &[2], [3_u64, 1 << 40].into_iter()).unwrap();
        assert_eq!(
            read_npy_u64(&set).unwrap(),
            (vec![2], vec![3, 1 << 40], data)
        );
        assert!(read_npy_i64(&set).is_err());
        assert!(write_npy_f64(&path, &[4], values.iter().copied()).is_err());
    }
}
