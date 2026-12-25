"""Force Pocket MuMu (Windows controlled side) to use a fixed frame rate.

The controller (phone) sends the frame rate in the "start video capture" request
(dword at offset 0 of the request object). streamer.dll copies that value into the
capture/sink/bitrate configuration. This tool patches streamer.dll so that the
request's fps field is overwritten with the target fps (default 120) on the
start-video-capture path.

Usage:
  python mumu_fps_patch.py status
  python mumu_fps_patch.py apply [--fps 120]
  python mumu_fps_patch.py restore

The patch redirects the handler prologue (0xafe870) to a small stub placed in a
code cave (0x264c5). Works together with mumu_hd_patch.py.
"""
from __future__ import annotations
import argparse
import hashlib
import shutil
import struct
import sys
from pathlib import Path

DEFAULT_DLL = Path(r"C:\Users\hai\MuMuPlayer\nx_main\streamer.dll")
BACKUP_SUFFIX = ".fps-backup"

SITE_RVA = 0xAFE870
SITE_ORIG = bytes.fromhex("4d8b6f68498b4d28")          # mov r13,[r15+68]; mov rcx,[r13+28]
BACK_RVA = 0xAFE878                                    # call 0x8f1bb0
CAVE_RVA = 0x264C5                                     # int3 padding, not part of a function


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


def build(site_off: int, cave_off: int, fps: int) -> tuple[bytes, bytes]:
    stub = (b"\x4d\x8b\x6f\x68"                          # mov r13,[r15+0x68]
            + b"\x41\xc7\x45\x00" + struct.pack("<I", fps)  # mov dword [r13], fps
            + b"\x49\x8b\x4d\x28")                       # mov rcx,[r13+0x28]
    jmp_back = 0xE9
    stub += struct.pack("<Bi", jmp_back, BACK_RVA - (CAVE_RVA + len(stub) + 5))
    rel = CAVE_RVA - (SITE_RVA + 5)
    site = struct.pack("<Bi", 0xE9, rel) + b"\x90\x90\x90"
    return site, stub


def status(dll: Path, data: bytes) -> int:
    site_off = rva_to_off(data, SITE_RVA)
    cave_off = rva_to_off(data, CAVE_RVA)
    site = data[site_off:site_off + 8]
    cave = data[cave_off:cave_off + 32]
    print(f"streamer.dll sha256: {hashlib.sha256(data).hexdigest()}")
    if site == SITE_ORIG:
        print("fps patch: NOT applied (original handler prologue)")
    elif site[0] == 0xE9 and site[5:8] == b"\x90\x90\x90":
        rel = struct.unpack_from("<i", site, 1)[0]
        tgt = SITE_RVA + 5 + rel
        fps = struct.unpack_from("<I", cave, 8)[0] if tgt == CAVE_RVA else None
        print(f"fps patch: applied, jmp->{tgt:#x}, target fps = {fps}")
    else:
        print(f"fps patch: UNKNOWN state, site bytes = {site.hex()}")
    return 0


def patch(dll: Path, fps: int, apply: bool) -> int:
    raw = dll.read_bytes()
    if raw[:2] != b"MZ":
        raise SystemExit("not a PE file")
    site_off = rva_to_off(raw, SITE_RVA)
    cave_off = rva_to_off(raw, CAVE_RVA)
    site = raw[site_off:site_off + 8]
    cave = raw[cave_off:cave_off + 32]

    if not apply:
        backup = dll.with_name(dll.name + BACKUP_SUFFIX)
        if not backup.exists():
            raise SystemExit(f"no backup at {backup}")
        shutil.copyfile(backup, dll)
        print(f"restored {dll} from {backup.name}")
        return 0

    if site not in (SITE_ORIG,) and not (site[0] == 0xE9 and site[5:8] == b"\x90\x90\x90"):
        raise SystemExit(f"unexpected bytes at patch site: {site.hex()}; refusing")
    if cave != b"\xcc" * 32 and not (cave[0:4] == b"\x4d\x8b\x6f\x68" and cave[16] == 0xE9):
        raise SystemExit("code cave is not empty; refusing")
    backup = dll.with_name(dll.name + BACKUP_SUFFIX)
    if not backup.exists():
        shutil.copyfile(dll, backup)
        print(f"backup: {backup}")
    new_site, stub = build(site_off, cave_off, fps)
    buf = bytearray(raw)
    buf[site_off:site_off + 8] = new_site
    buf[cave_off:cave_off + len(stub)] = stub
    # keep the cave tail as int3 padding
    tail_start = cave_off + len(stub)
    buf[tail_start:tail_start + 8] = b"\xcc" * 8
    dll.write_bytes(bytes(buf))
    print(f"patched fps -> {fps} (site {SITE_RVA:#x} -> cave {CAVE_RVA:#x}, stub {len(stub)} bytes)")
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("action", choices=("status", "apply", "restore"))
    ap.add_argument("--fps", type=int, default=120)
    ap.add_argument("--dll", type=Path, default=DEFAULT_DLL)
    args = ap.parse_args(argv)
    data = args.dll.read_bytes()
    if args.action == "status":
        return status(args.dll, data)
    if args.action == "apply":
        return patch(args.dll, args.fps, True)
    return patch(args.dll, args.fps, False)


if __name__ == "__main__":
    sys.exit(main())
