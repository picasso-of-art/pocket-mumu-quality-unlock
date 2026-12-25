"""Force Pocket MuMu (Windows controlled side) to use HD video for quality=1 requests.

MuMu's streamer.dll maps the phone's requested frame quality to (resolution, bitrate).
The phone consistently requests quality=1, which maps to 1280x720 / ~950 kbps.
This tool redirects the quality=1 branch to the HD branch inside the two switch
tables in streamer.dll, so the phone's request is honoured at 1080p (or higher).

Usage:
  python mumu_hd_patch.py status
  python mumu_hd_patch.py apply [--level 2|3|4]   (2=1080p, 3=1440p, 4=2160p)
  python mumu_hd_patch.py restore

Only edits streamer.dll; a byte-exact backup is kept next to it (streamer.dll.hd-backup).
"""
from __future__ import annotations
import argparse
import hashlib
import shutil
import struct
import sys
from pathlib import Path

DEFAULT_DLL = Path(r"C:\Users\hai\MuMuPlayer\nx_main\streamer.dll")
BACKUP_SUFFIX = ".hd-backup"

# RVA of the two jump tables (index = quality + 1, 6 entries, 4 bytes each).
RES_TABLE_RVA = 0xCDEFDC
BITRATE_TABLE_RVA = 0xCDEED0

# Case targets inside streamer.dll for each quality value.
RES_CASE = {2: 0xCDEFB8, 3: 0xCDEFC3, 4: 0xCDEFCE}       # 1080p / 2560x1440 / 3840x2160
BITRATE_CASE = {2: 0xCDEE28, 3: 0xCDEE18, 4: 0xCDEE20}

ORIGINAL_Q1_RES = 0xCDEFAD      # 1280x720
ORIGINAL_Q1_BITRATE = 0xCDEE13  # lowest bitrate tier


def sections(data: bytes):
    pe = struct.unpack_from("<I", data, 0x3C)[0]
    opt = pe + 24
    n = struct.unpack_from("<H", data, pe + 6)[0]
    start = opt + struct.unpack_from("<H", data, pe + 20)[0]
    out = []
    for i in range(n):
        name, _, va, sz, pos = struct.unpack_from("<8sIIII", data, start + 40 * i)
        out.append((name.rstrip(b"\0").decode("ascii", "replace"), va, sz, pos))
    return out


def rva_to_off(data: bytes, rva: int) -> int:
    for _, va, sz, pos in sections(data):
        if va <= rva < va + sz:
            return pos + (rva - va)
    raise ValueError(f"unmapped RVA {rva:#x}")


def read_table(data: bytes, rva: int) -> list[int]:
    off = rva_to_off(data, rva)
    return list(struct.unpack_from("<6I", data, off))


def status(dll: Path, data: bytes) -> int:
    res = read_table(data, RES_TABLE_RVA)
    bit = read_table(data, BITRATE_TABLE_RVA)
    print(f"streamer.dll sha256: {hashlib.sha256(data).hexdigest()}")
    print("resolution table [quality -1..4 + overflow]:")
    names = {0xCDEFAD: "1280x720", 0xCDEFB8: "1920x1080", 0xCDEFC3: "2560x1440", 0xCDEFCE: "3840x2160"}
    for i, v in enumerate(res):
        q = i - 1
        print(f"  q={q:+d}: {v:#010x} {names.get(v, '?')}")
    print("bitrate table:")
    bn = {0xCDEE13: "tier0", 0xCDEE28: "tier32", 0xCDEE18: "tier64", 0xCDEE20: "tier96"}
    for i, v in enumerate(bit):
        print(f"  q={i - 1:+d}: {v:#010x} {bn.get(v, '?')}")
    return 0


def patch(dll: Path, level: int, apply: bool) -> int:
    raw = dll.read_bytes()
    if raw[:2] != b"MZ":
        raise SystemExit("not a PE file")
    res_rva = RES_TABLE_RVA + 4 * 2   # quality=1 -> index 2
    bit_rva = BITRATE_TABLE_RVA + 4 * 2
    res_off = rva_to_off(raw, res_rva)
    bit_off = rva_to_off(raw, bit_rva)
    cur_res = struct.unpack_from("<I", raw, res_off)[0]
    cur_bit = struct.unpack_from("<I", raw, bit_off)[0]

    if apply:
        # accept either the untouched original or a previously patched value
        if cur_res not in (ORIGINAL_Q1_RES, RES_CASE[2], RES_CASE[3], RES_CASE[4]):
            raise SystemExit(f"unexpected quality=1 resolution entry {cur_res:#x}; refusing")
        if cur_bit not in (ORIGINAL_Q1_BITRATE, BITRATE_CASE[2], BITRATE_CASE[3], BITRATE_CASE[4]):
            raise SystemExit(f"unexpected quality=1 bitrate entry {cur_bit:#x}; refusing")
        backup = dll.with_name(dll.name + BACKUP_SUFFIX)
        if not backup.exists():
            shutil.copyfile(dll, backup)
            print(f"backup: {backup}")
            if hashlib.sha256(backup.read_bytes()).hexdigest() != hashlib.sha256(raw).hexdigest():
                raise SystemExit("backup verify failed")
        buf = bytearray(raw)
        struct.pack_into("<I", buf, res_off, RES_CASE[level])
        struct.pack_into("<I", buf, bit_off, BITRATE_CASE[level])
        if buf == raw:
            print("already patched to this level")
        dll.write_bytes(bytes(buf))
        print(f"patched quality=1 -> level {level} "
              f"(res {RES_CASE[level]:#x}, bitrate {BITRATE_CASE[level]:#x})")
    else:
        backup = dll.with_name(dll.name + BACKUP_SUFFIX)
        if not backup.exists():
            raise SystemExit(f"no backup at {backup}")
        shutil.copyfile(backup, dll)
        print(f"restored {dll} from {backup.name}")
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("action", choices=("status", "apply", "restore"))
    ap.add_argument("--level", type=int, default=2, choices=(2, 3, 4),
                    help="2=1080p, 3=1440p, 4=2160p (default 2)")
    ap.add_argument("--dll", type=Path, default=DEFAULT_DLL)
    args = ap.parse_args(argv)
    data = args.dll.read_bytes()
    if args.action == "status":
        return status(args.dll, data)
    if args.action == "apply":
        if not data:
            pass
        return patch(args.dll, args.level, True)
    return patch(args.dll, args.level, False)


if __name__ == "__main__":
    sys.exit(main())
