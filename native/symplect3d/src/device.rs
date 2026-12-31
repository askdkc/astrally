//! Windows devices, for the library and the command line tool.

use std::path::Path;

/// Devices such as `NUL` have no attributes on Windows.
pub(crate) fn is_windows_device(path: &Path) -> bool {
    cfg!(windows)
        && std::path::absolute(path)
            .is_ok_and(|full| full.as_os_str().as_encoded_bytes().starts_with(br"\\.\"))
}
