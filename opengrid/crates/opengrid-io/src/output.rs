use std::collections::BTreeMap;
use std::fs;
use std::io::Write;
use std::path::{Path, PathBuf};

use opengrid_geom::sha256::Sha256;
use schemars::JsonSchema;
use serde::{Deserialize, Serialize};

use crate::MeshIoError;

/// Length unit of every coordinate a writer emits; OpenGrid meshes are in
/// metres and a writer records the scale it applied.
#[derive(Debug, Clone, Copy, Default, PartialEq, Eq, Serialize, Deserialize, JsonSchema)]
pub enum ExportUnit {
    #[default]
    #[serde(rename = "m")]
    Metre,
    #[serde(rename = "mm")]
    Millimetre,
}

impl ExportUnit {
    pub fn scale_from_metres(self) -> f64 {
        match self {
            Self::Metre => 1.0,
            Self::Millimetre => 1000.0,
        }
    }
}

/// One writer's output: format, length unit, and the SHA-256 and size of
/// every file it wrote.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize, JsonSchema)]
pub struct WriteRecord {
    pub format: String,
    pub length_unit: ExportUnit,
    /// File name → SHA-256 of its bytes.
    pub files: BTreeMap<String, String>,
    /// File name → size in bytes.
    pub file_bytes: BTreeMap<String, u64>,
    pub bytes: u64,
}

pub(crate) fn write_file(path: &Path, contents: impl AsRef<[u8]>) -> Result<(), MeshIoError> {
    if let Some(parent) = path.parent() {
        fs::create_dir_all(parent).map_err(|source| MeshIoError::Write {
            path: parent.to_path_buf(),
            source,
        })?;
    }
    fs::write(path, contents).map_err(|source| MeshIoError::Write {
        path: path.to_path_buf(),
        source,
    })
}

/// The SHA-256 and size of a file, read in blocks.
pub fn file_sha256(path: &Path) -> std::io::Result<(String, u64)> {
    let mut digest = Sha256::new();
    let bytes = std::io::copy(&mut fs::File::open(path)?, &mut digest)?;
    Ok((hex::encode(digest.finalize()), bytes))
}

/// Bytes a [`HashedFile`] stages before hashing and writing them as one block.
const STAGED_BYTES: usize = 1 << 20;

/// A file whose bytes are hashed and counted as they are written, in blocks of
/// [`STAGED_BYTES`], so no writer holds a whole file in memory or reads it back.
pub(crate) struct HashedFile {
    path: PathBuf,
    file: fs::File,
    staged: Vec<u8>,
    digest: Sha256,
    bytes: u64,
}

impl HashedFile {
    pub(crate) fn create(path: &Path) -> Result<Self, MeshIoError> {
        if let Some(parent) = path.parent() {
            fs::create_dir_all(parent).map_err(|source| MeshIoError::Write {
                path: parent.to_path_buf(),
                source,
            })?;
        }
        let file = fs::File::create(path).map_err(|source| MeshIoError::Write {
            path: path.to_path_buf(),
            source,
        })?;
        Ok(Self {
            path: path.to_path_buf(),
            file,
            staged: Vec::with_capacity(STAGED_BYTES),
            digest: Sha256::new(),
            bytes: 0,
        })
    }

    fn drain(&mut self) -> std::io::Result<()> {
        if !self.staged.is_empty() {
            self.digest.update(&self.staged);
            self.file.write_all(&self.staged)?;
            self.bytes += self.staged.len() as u64;
            self.staged.clear();
        }
        Ok(())
    }

    /// Write the staged bytes and close the file; its SHA-256 and size.
    pub(crate) fn finish(mut self) -> Result<(String, u64), MeshIoError> {
        self.drain().map_err(|source| self.error(source))?;
        Ok((hex::encode(self.digest.finalize()), self.bytes))
    }

    /// The I/O error of a failed write to this file.
    pub(crate) fn error(&self, source: std::io::Error) -> MeshIoError {
        MeshIoError::Write {
            path: self.path.clone(),
            source,
        }
    }
}

impl Write for HashedFile {
    fn write(&mut self, data: &[u8]) -> std::io::Result<usize> {
        if self.staged.len() + data.len() > STAGED_BYTES {
            self.drain()?;
        }
        if data.len() >= STAGED_BYTES {
            self.digest.update(data);
            self.file.write_all(data)?;
            self.bytes += data.len() as u64;
        } else {
            self.staged.extend_from_slice(data);
        }
        Ok(data.len())
    }

    fn flush(&mut self) -> std::io::Result<()> {
        self.drain()?;
        self.file.flush()
    }
}

/// A writer's record from the hashes and sizes of the files it streamed.
pub(crate) fn record_streamed(
    format: &str,
    length_unit: ExportUnit,
    hashed: BTreeMap<String, (String, u64)>,
) -> WriteRecord {
    let mut files = BTreeMap::new();
    let mut file_bytes = BTreeMap::new();
    for (name, (sha256, bytes)) in hashed {
        files.insert(name.clone(), sha256);
        file_bytes.insert(name, bytes);
    }
    WriteRecord {
        format: format.to_string(),
        length_unit,
        bytes: file_bytes.values().sum(),
        files,
        file_bytes,
    }
}

/// Hash and size the named files a writer produced.
pub(crate) fn record_files(
    format: &str,
    length_unit: ExportUnit,
    paths: &BTreeMap<String, PathBuf>,
) -> Result<WriteRecord, MeshIoError> {
    let mut hashed = BTreeMap::new();
    for (name, path) in paths {
        let hash = file_sha256(path).map_err(|source| MeshIoError::Read {
            path: path.clone(),
            source,
        })?;
        hashed.insert(name.clone(), hash);
    }
    Ok(record_streamed(format, length_unit, hashed))
}

pub(crate) fn file_name(path: &Path) -> Result<String, MeshIoError> {
    path.file_name()
        .and_then(|name| name.to_str())
        .map(str::to_string)
        .ok_or_else(|| MeshIoError::Invalid(format!("{} has no UTF-8 file name", path.display())))
}
