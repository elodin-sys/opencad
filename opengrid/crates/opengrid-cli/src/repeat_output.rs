use std::fs;
use std::io::{self, Write};
use std::path::{Path, PathBuf};

/// Both pipelines must begin with fresh directories, including when callers
/// supply a pre-created empty output directory.
pub fn prepare(output: &Path) -> io::Result<()> {
    // A trailing slash or "/." can otherwise cause lstat to follow a final symlink.
    let path: PathBuf = output.components().collect();
    fs::create_dir_all(&path)?;
    if !fs::symlink_metadata(&path)?.is_dir() || fs::read_dir(&path)?.next().transpose()?.is_some()
    {
        return Err(io::Error::new(
            io::ErrorKind::AlreadyExists,
            format!(
                "repeat output must be a new or empty directory: {}",
                path.display()
            ),
        ));
    }
    // Creating 'a' exclusively also claims the directory between concurrent repeats.
    fs::create_dir(path.join("a"))?;
    fs::create_dir(path.join("b"))
}

pub fn publish(output: &Path, report: &serde_json::Value) -> io::Result<()> {
    let mut file = tempfile::NamedTempFile::new_in(output)?;
    file.write_all(&serde_json::to_vec_pretty(report)?)?;
    file.persist_noclobber(output.join("repeat.json"))?;
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn both_repeat_paths_preserve_an_occupied_destination() {
        let dir = tempfile::tempdir().unwrap();
        let keep = dir.path().join("keep");
        fs::write(&keep, b"existing data").unwrap();
        let missing = dir.path().join("no-such-input");
        let section = crate::section::repeat(&missing, &missing, None, None, dir.path());
        let row = crate::row::repeat(&missing, &missing, &Default::default(), dir.path());
        for result in [section, row] {
            assert!(result.unwrap_err().to_string().contains("new or empty"));
        }
        assert_eq!(fs::read(keep).unwrap(), b"existing data");
        assert_eq!(fs::read_dir(dir.path()).unwrap().count(), 1);
    }

    #[test]
    fn new_and_empty_destinations_accept_one_comparison() {
        let dir = tempfile::tempdir().unwrap();
        let existing = dir.path().join("empty");
        fs::create_dir(&existing).unwrap();
        for path in [existing, dir.path().join("new/nested")] {
            prepare(&path).unwrap();
            assert!(path.join("a").is_dir() && path.join("b").is_dir());
            publish(&path, &serde_json::json!(true)).unwrap();
            assert!(publish(&path, &serde_json::json!(false)).is_err());
            assert_eq!(fs::read(path.join("repeat.json")).unwrap(), b"true");
            assert!(prepare(&path).is_err());
        }
    }

    #[test]
    fn concurrent_repeats_claim_an_empty_output_only_once() {
        let dir = tempfile::tempdir().unwrap();
        let barrier = std::sync::Barrier::new(2);
        let compete = || {
            barrier.wait();
            prepare(dir.path()).is_ok()
        };
        std::thread::scope(|scope| {
            let first = scope.spawn(compete);
            assert_ne!(compete(), first.join().unwrap());
        });
    }

    #[cfg(unix)]
    #[test]
    fn output_symlink_cannot_claim_its_target() {
        let dir = tempfile::tempdir().unwrap();
        let target = dir.path().join("empty");
        fs::create_dir(&target).unwrap();
        let link = dir.path().join("link");
        std::os::unix::fs::symlink(&target, &link).unwrap();
        for path in [link.clone(), link.join(".")] {
            assert!(prepare(&path).is_err());
        }
        assert_eq!(fs::read_dir(target).unwrap().count(), 0);
        assert!(link.is_symlink());
    }
}
