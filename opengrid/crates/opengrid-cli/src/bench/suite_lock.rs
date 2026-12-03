//! Keep the build gate in bench/locked_build.py in sync with these two flock paths.
use std::fs::{self, File, OpenOptions};
use std::io;
use std::os::fd::AsRawFd;
use std::os::unix::fs::{MetadataExt, OpenOptionsExt};
use std::os::unix::process::CommandExt;
use std::path::Path;
use std::process::Command;

fn take(path: &Path, owner: Option<u32>) -> io::Result<File> {
    let file = OpenOptions::new()
        .create(true)
        .truncate(false)
        .read(true)
        .write(true)
        .mode(if owner.is_some() { 0o600 } else { 0o666 })
        .custom_flags(libc::O_NOFOLLOW | libc::O_NONBLOCK)
        .open(path)?;
    let stat = file.metadata()?;
    if !stat.is_file() || owner.is_some_and(|id| id != stat.uid()) {
        return Err(io::Error::other(format!(
            "unexpected lock file {}",
            path.display()
        )));
    }
    file.try_lock().map_err(|error| match error {
        std::fs::TryLockError::WouldBlock => io::Error::new(
            io::ErrorKind::WouldBlock,
            format!("another OpenGrid benchmark holds {}", path.display()),
        ),
        std::fs::TryLockError::Error(source) => source,
    })?;

    Ok(file)
}

pub(super) fn acquire(output_root: &Path) -> io::Result<[File; 2]> {
    // The host's /var/tmp is shared across checkouts, shells and per-process TMPDIR settings.
    // SAFETY: geteuid takes no arguments and cannot fail.
    let uid = unsafe { libc::geteuid() };
    let account = Path::new("/var/tmp").join(format!("opengrid-bench-{uid}.lock"));
    acquire_at(&account, uid, output_root)
}

fn acquire_at(account: &Path, uid: u32, output_root: &Path) -> io::Result<[File; 2]> {
    let account_lock = take(account, Some(uid))?;
    fs::create_dir_all(output_root)?;
    let output_lock = take(&output_root.join(".opengrid-suite.lock"), None)?;
    Ok([account_lock, output_lock])
}

/// A surviving sample must keep its parent's reservations until the workload ends.
pub(super) fn inherit(command: &mut Command, locks: &[File; 2]) {
    let fds = [locks[0].as_raw_fd(), locks[1].as_raw_fd()];
    // SAFETY: called only for the suite's direct child. Both descriptors remain open in the
    // driver through spawn. fcntl is async-signal-safe and runs only in the forked child.
    unsafe {
        command.pre_exec(move || {
            for fd in fds {
                if libc::fcntl(fd, libc::F_SETFD, 0) == -1 {
                    return Err(io::Error::last_os_error());
                }
            }
            Ok(())
        });
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::process::Stdio;

    #[test]
    fn account_and_output_are_independently_exclusive_even_if_the_driver_dies() {
        let root = tempfile::tempdir().unwrap();
        let first = root.path().join("first-runner");
        let second = root.path().join("second-runner");
        let output = root.path().join("results");
        let elsewhere = root.path().join("other-results");
        let uid = root.path().metadata().unwrap().uid();
        let lease = acquire_at(&first, uid, &output).unwrap();

        let mut sample = Command::new("cat");
        sample.stdin(Stdio::piped()).stdout(Stdio::null());
        inherit(&mut sample, &lease);
        let mut child = sample.spawn().unwrap();
        drop(lease);
        let same_runner = acquire_at(&first, uid, &elsewhere).unwrap_err();
        let same_output = acquire_at(&second, uid, &output).unwrap_err();
        assert_eq!(same_runner.kind(), io::ErrorKind::WouldBlock);
        assert_eq!(same_output.kind(), io::ErrorKind::WouldBlock);
        assert!(!elsewhere.exists());
        // Failure on the second lock releases the first one.
        drop(acquire_at(&second, uid, &elsewhere).unwrap());
        drop(child.stdin.take());
        assert!(child.wait().unwrap().success());
        assert!(acquire_at(&first, uid, &output).is_ok());
    }
}
