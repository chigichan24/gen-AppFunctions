//! A stand-in for the Cuttlefish host service behind the OEM lock HAL.
//!
//! Cuttlefish's OEM lock HAL (`android.hardware.oemlock-service.remote`)
//! asks the host's secure_env over a console (`/dev/hvc10`), and Android's
//! system server waits for that HAL while it boots. gen has no such host
//! service, so this answers in the guest instead: it makes a
//! pseudo-terminal, links it at the console's path, and answers every
//! request as an unlocked-device host would, keeping the values set.
//!
//! Messages are Cuttlefish's `transport::RawMessage`: a little-endian u32
//! whose bit 0 says "response", bit 1 "error" and bits 2.. the command,
//! then a u32 payload size and the payload. A request's command is the
//! field (`secure_env::OemLockField`); a get has no payload, a set one
//! bool. Every answer carries the field's value as one bool.

use std::collections::HashMap;
use std::ffi::CStr;
use std::fs::File;
use std::io::{Read, Write};
use std::os::fd::{AsRawFd, FromRawFd};

const RESPONSE: u32 = 1;
const MAX_PAYLOAD: u32 = 4096;

/// The answer to one request, given the values set so far.
pub fn answer(values: &mut HashMap<u32, bool>, header: u32, payload: &[u8]) -> Vec<u8> {
    let field = header >> 2;
    if let Some(&value) = payload.first() {
        values.insert(field, value != 0);
    }
    let value = *values.get(&field).unwrap_or(&false);
    let mut out = Vec::with_capacity(9);
    out.extend_from_slice(&((field << 2) | RESPONSE).to_le_bytes());
    out.extend_from_slice(&1u32.to_le_bytes());
    out.push(value as u8);
    out
}

fn raw(fd: i32) {
    // SAFETY: termios calls on an open descriptor, with a zeroed struct
    // that tcgetattr fills in.
    unsafe {
        let mut t: libc::termios = std::mem::zeroed();
        if libc::tcgetattr(fd, &mut t) == 0 {
            libc::cfmakeraw(&mut t);
            libc::tcsetattr(fd, libc::TCSANOW, &t);
        }
    }
}

/// Make the pseudo-terminal, link it at `path` and serve it forever.
pub fn serve(path: &str) -> Result<(), String> {
    // SAFETY: plain libc calls; every result is checked, and the name
    // buffer is large enough and NUL-terminated by ptsname_r.
    let (master, slave_name) = unsafe {
        let fd = libc::posix_openpt(libc::O_RDWR | libc::O_NOCTTY);
        if fd < 0 || libc::grantpt(fd) != 0 || libc::unlockpt(fd) != 0 {
            return Err(format!("no pseudo-terminal: {}", std::io::Error::last_os_error()));
        }
        let mut name = [0 as libc::c_char; 128];
        if libc::ptsname_r(fd, name.as_mut_ptr(), name.len()) != 0 {
            return Err("ptsname failed".into());
        }
        (File::from_raw_fd(fd), CStr::from_ptr(name.as_ptr()).to_string_lossy().into_owned())
    };
    // Keep the terminal end open and raw, so the HAL's bytes pass
    // unchanged; the HAL runs as its own user.
    let slave = std::fs::OpenOptions::new().read(true).write(true).open(&slave_name).map_err(|e| e.to_string())?;
    raw(slave.as_raw_fd());
    use std::os::unix::fs::PermissionsExt;
    std::fs::set_permissions(&slave_name, std::fs::Permissions::from_mode(0o666)).map_err(|e| e.to_string())?;
    let _ = std::fs::remove_file(path);
    std::os::unix::fs::symlink(&slave_name, path).map_err(|e| format!("{path}: {e}"))?;
    crate::log(&format!("OEM lock host stand-in on {path} ({slave_name})"));
    let mut master = master;
    let mut values = HashMap::new();
    loop {
        let mut head = [0u8; 8];
        master.read_exact(&mut head).map_err(|e| e.to_string())?;
        let header = u32::from_le_bytes(head[0..4].try_into().unwrap());
        let size = u32::from_le_bytes(head[4..8].try_into().unwrap());
        if size > MAX_PAYLOAD {
            return Err(format!("a request of {size} bytes"));
        }
        let mut payload = vec![0; size as usize];
        master.read_exact(&mut payload).map_err(|e| e.to_string())?;
        master.write_all(&answer(&mut values, header, &payload)).map_err(|e| e.to_string())?;
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn get_set_get() {
        let mut v = HashMap::new();
        let get = 2 << 2;
        assert_eq!(answer(&mut v, get, &[]), [(2 << 2) | 1, 0, 0, 0, 1, 0, 0, 0, 0]);
        assert_eq!(answer(&mut v, get, &[1]), [(2 << 2) | 1, 0, 0, 0, 1, 0, 0, 0, 1]);
        assert_eq!(answer(&mut v, get, &[]), [(2 << 2) | 1, 0, 0, 0, 1, 0, 0, 0, 1]);
    }
}
