use std::ffi::c_char;
use std::fs::File;
use std::io::Read;
use std::path::{Component, Path};
use std::slice;
use std::thread;

const FILE_LIMIT: usize = 2_000_000;
const LIBRARY_LIMIT: usize = 32_000_000;
const DOCUMENT_LIMIT: usize = 1_000;
const PATH_INPUT_LIMIT: usize = 1_048_576;
const WORKER_LIMIT: usize = 8;

#[cfg(windows)]
mod platform {
    use std::ffi::OsString;
    use std::fs::{self, File, OpenOptions};
    use std::os::windows::ffi::OsStringExt;
    use std::os::windows::fs::{MetadataExt, OpenOptionsExt};
    use std::os::windows::io::{AsRawHandle, RawHandle};
    use std::path::{Component, Path, PathBuf, Prefix};

    const OPEN_REPARSE_POINT: u32 = 0x0020_0000;
    const REPARSE_POINT: u32 = 0x0000_0400;
    const SEQUENTIAL_SCAN: u32 = 0x0800_0000;

    #[link(name = "kernel32")]
    extern "system" {
        fn GetFinalPathNameByHandleW(handle: RawHandle, path: *mut u16, cap: u32, flags: u32) -> u32;
    }

    fn path_for_handle(file: &File) -> Option<PathBuf> {
        let mut local = [0u16; 512];
        // Flags zero request the normalized DOS-volume path.
        let size = unsafe {
            GetFinalPathNameByHandleW(file.as_raw_handle(), local.as_mut_ptr(), local.len() as u32, 0)
        } as usize;
        if size == 0 {
            return None;
        }
        if size < local.len() {
            return Some(PathBuf::from(OsString::from_wide(&local[..size])));
        }
        if size > 32_768 {
            return None;
        }
        let mut extended = vec![0u16; size];
        let length = unsafe {
            GetFinalPathNameByHandleW(
                file.as_raw_handle(),
                extended.as_mut_ptr(),
                extended.len() as u32,
                0,
            )
        } as usize;
        (length > 0 && length < extended.len())
            .then(|| PathBuf::from(OsString::from_wide(&extended[..length])))
    }

    pub struct Root(PathBuf);

    impl Root {
        pub fn open(path: &Path) -> Option<Self> {
            if !path.is_absolute() {
                return None;
            }
            let Component::Prefix(prefix) = path.components().next()? else {
                return None;
            };
            let expected = match prefix.kind() {
                Prefix::Disk(_) => PathBuf::from(format!(r"\\?\{}", path.to_str()?)),
                Prefix::VerbatimDisk(_) => path.to_path_buf(),
                _ => return None,
            };
            let observed = fs::canonicalize(&expected).ok()?;
            (observed == expected).then_some(Self(observed))
        }

        pub fn open_document(&self, relative: &Path) -> Option<(File, u64)> {
            let path = self.0.join(relative);
            let file = OpenOptions::new()
                .read(true)
                .custom_flags(OPEN_REPARSE_POINT | SEQUENTIAL_SCAN)
                .open(&path)
                .ok()?;
            // All reads below use the same opened handle that passed these checks.
            let meta = file.metadata().ok()?;
            if !meta.is_file() || meta.file_attributes() & REPARSE_POINT != 0
                || path_for_handle(&file)? != path
            {
                return None;
            }
            Some((file, meta.len()))
        }

        pub fn still_current(&self) -> bool {
            fs::canonicalize(&self.0).is_ok_and(|path| path == self.0)
        }
    }
}

#[cfg(all(target_os = "linux", target_arch = "x86_64"))]
mod platform {
    use std::ffi::{c_long, CString};
    use std::fs::{self, File, OpenOptions};
    use std::mem::size_of;
    use std::os::fd::{AsRawFd, FromRawFd};
    use std::os::unix::ffi::OsStrExt;
    use std::os::unix::fs::{MetadataExt, OpenOptionsExt};
    use std::path::{Path, PathBuf};

    // Linux x86-64 UAPI. On a kernel without openat2 the host fallback owns the read.
    const SYS_OPENAT2: c_long = 437;
    const O_DIRECTORY: i32 = 0o200000;
    const O_NOFOLLOW: i32 = 0o400000;
    const O_CLOEXEC: i32 = 0o2000000;
    const O_NONBLOCK: i32 = 0o4000;
    const RESOLVE_NO_SYMLINKS: u64 = 0x04;
    const RESOLVE_BENEATH: u64 = 0x08;

    #[repr(C)]
    struct OpenHow {
        flags: u64,
        mode: u64,
        resolve: u64,
    }

    extern "C" {
        fn syscall(number: c_long, ...) -> c_long;
    }

    pub struct Root {
        path: PathBuf,
        directory: File,
        device: u64,
        inode: u64,
    }

    impl Root {
        pub fn open(path: &Path) -> Option<Self> {
            if !path.is_absolute() || fs::canonicalize(path).ok()? != path {
                return None;
            }
            let directory = OpenOptions::new()
                .read(true)
                .custom_flags(O_DIRECTORY | O_NOFOLLOW)
                .open(path)
                .ok()?;
            let meta = directory.metadata().ok()?;
            let root = Self { path: path.to_owned(), directory, device: meta.dev(), inode: meta.ino() };
            root.still_current().then_some(root)
        }

        pub fn open_document(&self, relative: &Path) -> Option<(File, u64)> {
            let name = CString::new(relative.as_os_str().as_bytes()).ok()?;
            let how = OpenHow {
                flags: (O_CLOEXEC | O_NONBLOCK) as u64,
                mode: 0,
                resolve: RESOLVE_BENEATH | RESOLVE_NO_SYMLINKS,
            };
            let fd = unsafe {
                syscall(
                    SYS_OPENAT2,
                    self.directory.as_raw_fd(),
                    name.as_ptr(),
                    &how as *const OpenHow,
                    size_of::<OpenHow>(),
                )
            };
            if fd < 0 {
                return None;
            }
            // openat2 resolved the name under the opened directory without
            // following links. Take ownership of that fd before reading it.
            let file = unsafe { File::from_raw_fd(fd as i32) };
            let meta = file.metadata().ok()?;
            meta.is_file().then_some((file, meta.len()))
        }

        pub fn still_current(&self) -> bool {
            fs::symlink_metadata(&self.path).is_ok_and(|meta| {
                meta.is_dir() && meta.dev() == self.device && meta.ino() == self.inode
            })
        }
    }
}

#[cfg(not(any(windows, all(target_os = "linux", target_arch = "x86_64"))))]
compile_error!("This bench supports Windows and Linux x86-64.");

use platform::Root;

#[repr(C)]
pub struct Piece {
    data: *const u8,
    len: usize,
}

fn parse_paths(request: &[u8]) -> Option<Vec<&Path>> {
    let text = std::str::from_utf8(request).ok()?;
    let mut names = Vec::new();
    for name in text.split('\0') {
        let path = Path::new(name);
        if names.len() >= DOCUMENT_LIMIT || name.is_empty() || name.contains([':', '\\'])
            || name.split('/').any(|part| part.is_empty() || part == "." || part == "..")
            || !path.components().all(|part| matches!(part, Component::Normal(_)))
        {
            return None;
        }
        names.push(path);
    }
    Some(names)
}

fn document_matches(root: &Root, path: &Path, bytes: &[u8], scratch: &mut [u8]) -> bool {
    let Some((mut file, len)) = root.open_document(path) else {
        return false;
    };
    if len != bytes.len() as u64 {
        return false;
    }
    for chunk in bytes.chunks(scratch.len()) {
        let window = &mut scratch[..chunk.len()];
        if file.read_exact(window).is_err() || chunk != window {
            return false;
        }
    }
    matches!(file.read(&mut scratch[..1]), Ok(0))
}

fn all_match(root: &Root, paths: &[&Path], expected: &[&[u8]], workers: usize) -> bool {
    let workers = workers.clamp(1, WORKER_LIMIT).min(paths.len());
    let compare_group = |paths: &[&Path], expected: &[&[u8]]| {
        let mut scratch = [0u8; 16 * 1024];
        paths.iter().zip(expected).all(|(path, bytes)| document_matches(root, path, bytes, &mut scratch))
    };
    if workers == 1 {
        return compare_group(paths, expected);
    }
    let per_worker = paths.len().div_ceil(workers);
    thread::scope(|scope| {
        let jobs: Vec<_> = paths.chunks(per_worker).zip(expected.chunks(per_worker))
            .map(|(names, bytes)| scope.spawn(|| compare_group(names, bytes)))
            .collect();
        jobs.into_iter().fold(true, |matched, job| job.join().unwrap_or(false) && matched)
    })
}

/// The root, paths and all expected byte ranges must remain valid during this call.
#[no_mangle]
pub unsafe extern "C" fn taki_knowledge_same_v1(
    root: *const c_char, root_len: usize, request: *const u8, request_len: usize,
    expected: *const Piece, count: usize, workers: usize,
) -> bool {
    if root.is_null() || request.is_null() || expected.is_null()
        || root_len == 0 || root_len > PATH_INPUT_LIMIT || request_len == 0
        || request_len > PATH_INPUT_LIMIT || count == 0 || count > DOCUMENT_LIMIT
    {
        return false;
    }
    std::panic::catch_unwind(|| {
        let root_text = std::str::from_utf8(slice::from_raw_parts(root.cast::<u8>(), root_len)).ok()?;
        let paths = parse_paths(slice::from_raw_parts(request, request_len))?;
        if paths.len() != count {
            return None;
        }
        let mut total = 0;
        let values = slice::from_raw_parts(expected, count).iter().map(|piece| {
            total += piece.len.min(FILE_LIMIT + 1);
            if piece.data.is_null() || piece.len > FILE_LIMIT || total > LIBRARY_LIMIT {
                return None;
            }
            Some(slice::from_raw_parts(piece.data, piece.len))
        }).collect::<Option<Vec<_>>>()?;
        let root = Root::open(Path::new(root_text))?;
        Some(all_match(&root, &paths, &values, workers) && root.still_current())
    }).ok().flatten().unwrap_or(false)
}

#[cfg(test)]
mod tests {
    use super::{parse_paths, DOCUMENT_LIMIT};

    #[test]
    fn input_is_relative_and_bounded() {
        assert_eq!(parse_paths("a.md\0资料/b.md".as_bytes()).unwrap().len(), 2);
        for input in ["", "a.md\0", "/absolute.md", "a//b.md", "../b.md", "a/./b.md", "x:y", "x\\y"] {
            assert!(parse_paths(input.as_bytes()).is_none(), "{input:?}");
        }
        assert!(parse_paths("a.md\0".repeat(DOCUMENT_LIMIT + 1).as_bytes()).is_none());
    }
}
