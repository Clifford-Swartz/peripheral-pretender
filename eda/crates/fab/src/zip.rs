// Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
//! A ZIP writer for fabrication packets: deflate, no directories, fixed
//! timestamps, so the same design always makes the same archive bytes.

fn crc32(data: &[u8]) -> u32 {
    let mut table = [0u32; 256];
    for (i, slot) in table.iter_mut().enumerate() {
        let mut c = i as u32;
        for _ in 0..8 {
            c = if c & 1 != 0 { 0xEDB8_8320 ^ (c >> 1) } else { c >> 1 };
        }
        *slot = c;
    }
    let mut crc = 0xFFFF_FFFFu32;
    for b in data {
        crc = table[((crc ^ *b as u32) & 0xFF) as usize] ^ (crc >> 8);
    }
    !crc
}

/// 1980-01-01 00:00:00, the earliest DOS date.
const DOS_TIME: u16 = 0;
const DOS_DATE: u16 = 0x0021;

/// Build an archive from (name, contents). Names must be plain file
/// names: no path separators, so nothing can unpack outside a folder.
pub fn archive(files: &[(String, Vec<u8>)]) -> Result<Vec<u8>, String> {
    let mut out: Vec<u8> = Vec::new();
    let mut central: Vec<u8> = Vec::new();
    for (name, data) in files {
        if name.is_empty() || name.contains(['/', '\\', ':']) || name == "." || name == ".." || !name.is_ascii() {
            return Err(format!("'{name}' is not a plain file name"));
        }
        let packed = miniz_oxide::deflate::compress_to_vec(data, 6);
        let crc = crc32(data);
        let offset = out.len() as u32;
        let (method, body): (u16, &[u8]) = if packed.len() < data.len() { (8, &packed) } else { (0, data) };
        let mut local = Vec::new();
        local.extend(0x0403_4b50u32.to_le_bytes());
        local.extend(20u16.to_le_bytes());
        local.extend(0u16.to_le_bytes());
        local.extend(method.to_le_bytes());
        local.extend(DOS_TIME.to_le_bytes());
        local.extend(DOS_DATE.to_le_bytes());
        local.extend(crc.to_le_bytes());
        local.extend((body.len() as u32).to_le_bytes());
        local.extend((data.len() as u32).to_le_bytes());
        local.extend((name.len() as u16).to_le_bytes());
        local.extend(0u16.to_le_bytes());
        out.extend(&local);
        out.extend(name.as_bytes());
        out.extend(body);
        central.extend(0x0201_4b50u32.to_le_bytes());
        central.extend(20u16.to_le_bytes());
        central.extend(&local[4..30]);
        central.extend(0u16.to_le_bytes()); // comment length
        central.extend(0u16.to_le_bytes()); // disk
        central.extend(0u16.to_le_bytes()); // internal attributes
        central.extend(0u32.to_le_bytes()); // external attributes
        central.extend(offset.to_le_bytes());
        central.extend(name.as_bytes());
    }
    let start = out.len() as u32;
    out.extend(&central);
    out.extend(0x0605_4b50u32.to_le_bytes());
    out.extend(0u16.to_le_bytes());
    out.extend(0u16.to_le_bytes());
    out.extend((files.len() as u16).to_le_bytes());
    out.extend((files.len() as u16).to_le_bytes());
    out.extend((central.len() as u32).to_le_bytes());
    out.extend(start.to_le_bytes());
    out.extend(0u16.to_le_bytes());
    Ok(out)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn archive_is_well_formed_and_reproducible() {
        assert_eq!(crc32(b"123456789"), 0xCBF4_3926);
        let files = vec![("a.gtl".to_string(), b"G04 hello*\nM02*\n".repeat(50)), ("b.drl".to_string(), b"M48\n".to_vec())];
        let z = archive(&files).unwrap();
        assert_eq!(&z[..4], b"PK\x03\x04");
        assert_eq!(z, archive(&files).unwrap());
        // The end record points at a central directory with two entries.
        let end = z.len() - 22;
        assert_eq!(&z[end..end + 4], b"PK\x05\x06");
        assert_eq!(u16::from_le_bytes([z[end + 10], z[end + 11]]), 2);
        let start = u32::from_le_bytes([z[end + 16], z[end + 17], z[end + 18], z[end + 19]]) as usize;
        assert_eq!(&z[start..start + 4], b"PK\x01\x02");
        // First entry is deflated and inflates back to its contents.
        let name_len = u16::from_le_bytes([z[26], z[27]]) as usize;
        let size = u32::from_le_bytes([z[18], z[19], z[20], z[21]]) as usize;
        let body = &z[30 + name_len..30 + name_len + size];
        assert_eq!(miniz_oxide::inflate::decompress_to_vec(body).unwrap(), files[0].1);
        for bad in ["../x", "a/b", "c:\\x", ""] {
            assert!(archive(&[(bad.to_string(), vec![])]).is_err());
        }
    }
}
