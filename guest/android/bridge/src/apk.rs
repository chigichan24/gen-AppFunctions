//! One file out of an APK (a zip archive): enough of the zip format to read
//! the AppFunctions metadata asset, stored or deflated. Zip64 archives and
//! encrypted entries are not read.

use std::fs::File;
use std::io::{Read, Seek, SeekFrom};

const END: u32 = 0x0605_4b50;
const CENTRAL: u32 = 0x0201_4b50;
const LOCAL: u32 = 0x0403_4b50;
/// The largest asset read: metadata is a few kilobytes.
const MAX_SIZE: u32 = 16 << 20;

fn u16_at(b: &[u8], at: usize) -> Option<u16> {
    Some(u16::from_le_bytes(b.get(at..at + 2)?.try_into().ok()?))
}

fn u32_at(b: &[u8], at: usize) -> Option<u32> {
    Some(u32::from_le_bytes(b.get(at..at + 4)?.try_into().ok()?))
}

fn read_at(f: &mut File, at: u64, len: usize) -> Result<Vec<u8>, String> {
    let mut buf = vec![0; len];
    f.seek(SeekFrom::Start(at)).map_err(|e| e.to_string())?;
    f.read_exact(&mut buf).map_err(|e| e.to_string())?;
    Ok(buf)
}

/// The contents of `name` in the archive at `path`, or `None` if it has no
/// such entry.
pub fn read_entry(path: &str, name: &str) -> Result<Option<Vec<u8>>, String> {
    let mut f = File::open(path).map_err(|e| format!("{path}: {e}"))?;
    let size = f.seek(SeekFrom::End(0)).map_err(|e| e.to_string())?;
    // The end record is the last thing, after a comment of up to 64 KiB.
    let tail_len = size.min(22 + 0xffff);
    let tail = read_at(&mut f, size - tail_len, tail_len as usize)?;
    let end = (0..=tail.len().saturating_sub(22))
        .rev()
        .find(|&i| u32_at(&tail, i) == Some(END))
        .ok_or("not a zip archive")?;
    let entries = u16_at(&tail, end + 10).unwrap() as usize;
    let dir_len = u32_at(&tail, end + 12).unwrap() as usize;
    let dir_at = u32_at(&tail, end + 16).unwrap() as u64;
    if entries == 0xffff || dir_at == 0xffff_ffff || dir_at + dir_len as u64 > size {
        return Err("zip64 archives are not read".into());
    }
    let dir = read_at(&mut f, dir_at, dir_len)?;
    let mut at = 0;
    for _ in 0..entries {
        let bad = || "a broken central directory".to_string();
        if u32_at(&dir, at) != Some(CENTRAL) {
            return Err(bad());
        }
        let flags = u16_at(&dir, at + 8).ok_or_else(bad)?;
        let method = u16_at(&dir, at + 10).ok_or_else(bad)?;
        let packed = u32_at(&dir, at + 20).ok_or_else(bad)?;
        let unpacked = u32_at(&dir, at + 24).ok_or_else(bad)?;
        let name_len = u16_at(&dir, at + 28).ok_or_else(bad)? as usize;
        let extra_len = u16_at(&dir, at + 30).ok_or_else(bad)? as usize;
        let comment_len = u16_at(&dir, at + 32).ok_or_else(bad)? as usize;
        let local_at = u32_at(&dir, at + 42).ok_or_else(bad)? as u64;
        let entry_name = dir.get(at + 46..at + 46 + name_len).ok_or_else(bad)?;
        at += 46 + name_len + extra_len + comment_len;
        if entry_name != name.as_bytes() {
            continue;
        }
        if flags & 1 != 0 || packed > MAX_SIZE || unpacked > MAX_SIZE {
            return Err(format!("{name}: encrypted or too large"));
        }
        let local = read_at(&mut f, local_at, 30)?;
        if u32_at(&local, 0) != Some(LOCAL) {
            return Err(format!("{name}: a broken local header"));
        }
        let skip = 30 + u16_at(&local, 26).unwrap() as u64 + u16_at(&local, 28).unwrap() as u64;
        let data = read_at(&mut f, local_at + skip, packed as usize)?;
        return match method {
            0 => Ok(Some(data)),
            8 => miniz_oxide::inflate::decompress_to_vec_with_limit(&data, unpacked as usize)
                .map(Some)
                .map_err(|e| format!("{name}: {e:?}")),
            m => Err(format!("{name}: compression method {m}")),
        };
    }
    Ok(None)
}
