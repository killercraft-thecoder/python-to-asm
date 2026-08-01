# assembler.py
import os
import platform
import sys
import subprocess
import shutil
import tempfile
import struct
from typing import Optional, Tuple

# ----------------------------
# Backend detection
# ----------------------------

def _which(*names: str) -> Optional[str]:
    for n in names:
        p = shutil.which(n)
        if p:
            return p
    return None

def _detect_backend(preferred: Optional[str] = None) -> str:
    """
    Returns one of: 'llvm-mc', 'as', 'nasm'
    Preference order:
      - preferred if found
      - llvm-mc (LLVM assembler)
      - as (GNU assembler)
      - nasm (x86/x64 only; NASM syntax required)
    """
    if preferred:
        found = _which(preferred)
        if not found:
            raise RuntimeError(f"Requested assembler '{preferred}' not found on PATH")
        return preferred

    if _which("llvm-mc"):
        return "llvm-mc"
    if _which("as"):  # GNU as / gas
        return "as"
    if _which("nasm"):
        return "nasm"
    raise RuntimeError("No assembler found. Install LLVM (llvm-mc) or GNU binutils (as), or NASM.")


# ----------------------------
# Arch and platform helpers
# ----------------------------

def _triple_for_arch(arch: str) -> str:
    """
    Target triple for llvm-mc.
    We pick platform-aware triples to produce COFF objects on Windows, ELF elsewhere.
    """
    is_windows = os.name == "nt"
    if arch == "x64":
        return "x86_64-pc-windows-msvc" if is_windows else "x86_64-pc-linux-gnu"
    if arch == "x86":
        return "i686-pc-windows-msvc" if is_windows else "i386-pc-linux-gnu"
    if arch == "arm64":
        return "aarch64-pc-windows-msvc" if is_windows else "aarch64-pc-linux-gnu"
    raise ValueError(f"Unsupported arch: {arch}")

def _validate_arch_for_backend(arch: str, backend: str) -> None:
    if backend == "nasm" and arch == "arm64":
        raise RuntimeError("NASM does not support ARM64. Use llvm-mc or as.")


# ----------------------------
# Assemble using external tools
# ----------------------------

def _assemble_with_llvm_mc(asm_path: str, obj_path: str, arch: str) -> None:
    triple = _triple_for_arch(arch)
    cmd = ["llvm-mc", f"--triple={triple}", "-filetype=obj", asm_path, "-o", obj_path]
    subprocess.run(cmd, check=True)

def _assemble_with_as(asm_path: str, obj_path: str, arch: str) -> None:
    # GNU as accepts --32/--64 for x86; for aarch64 just run plain.
    args = ["as"]
    if arch == "x64":
        args.append("--64")
    elif arch == "x86":
        args.append("--32")
    # AArch64 gas typically doesn't need a mode flag.
    args += [asm_path, "-o", obj_path]
    subprocess.run(args, check=True)

def _assemble_with_nasm(asm_path: str, obj_path: str, arch: str) -> None:
    # NASM requires NASM syntax and explicit format selection.
    fmt = {"x64": "win64" if os.name == "nt" else "elf64",
           "x86": "win32" if os.name == "nt" else "elf32"}[arch]
    cmd = ["nasm", "-f", fmt, asm_path, "-o", obj_path]
    subprocess.run(cmd, check=True)


def _assemble_to_object(assembly_code: str, arch: str, backend: Optional[str]) -> Tuple[bytes, str]:
    """
    Assemble assembly_code into an object file (COFF/ELF/Mach-O depending on backend/triple).
    Returns (object_bytes, obj_path).
    """
    chosen = _detect_backend(backend)
    _validate_arch_for_backend(arch, chosen)

    with tempfile.TemporaryDirectory() as tmp:
        asm_path = os.path.join(tmp, "input.s")
        obj_path = os.path.join(tmp, "output.o")

        with open(asm_path, "w", encoding="utf-8") as f:
            f.write(assembly_code)

        if chosen == "llvm-mc":
            _assemble_with_llvm_mc(asm_path, obj_path, arch)
        elif chosen == "as":
            _assemble_with_as(asm_path, obj_path, arch)
        elif chosen == "nasm":
            _assemble_with_nasm(asm_path, obj_path, arch)
        else:
            raise RuntimeError(f"Unsupported backend: {chosen}")

        with open(obj_path, "rb") as f:
            obj_bytes = f.read()

        # Keep obj_path around by copying to a stable temp file
        # so callers can inspect it after return if needed.
        stable_tmp = tempfile.NamedTemporaryFile(delete=False, suffix=".o")
        stable_tmp.write(obj_bytes)
        stable_tmp.flush()
        stable_tmp.close()
        return obj_bytes, stable_tmp.name


# ----------------------------
# Public API
# ----------------------------

def build(assembly_code: str, arch: str = "x64", backend: Optional[str] = None) -> bytes:
    """
    Assemble full assembly (with directives/labels) into an object file.
    - arch: 'x64', 'x86', 'arm64'
    - backend: None for auto-detect, or one of {'llvm-mc','as','nasm'}
      Note: 'nasm' requires NASM syntax and does not support ARM64.
    Returns raw object file bytes (COFF on Windows, ELF elsewhere).
    """
    obj_bytes, _ = _assemble_to_object(assembly_code, arch, backend)
    return obj_bytes

def build_x64(assembly_code: str, backend: Optional[str] = None) -> bytes:
    return build(assembly_code, arch="x64", backend=backend)

def build_x86(assembly_code: str, backend: Optional[str] = None) -> bytes:
    return build(assembly_code, arch="x86", backend=backend)

def build_arm64(assembly_code: str, backend: Optional[str] = None) -> bytes:
    return build(assembly_code, arch="arm64", backend=backend)


def extract_text_section(obj_bytes: bytes) -> bytes:
    if os.name == "nt" or sys.platform.startswith("win"):
        # Parse COFF/PE object (Windows)
        return extract_text_section_coff(obj_bytes)
    else:
        # Parse ELF object (Linux/macOS)
        return extract_text_section_elf(obj_bytes)



def extract_text_section_elf(obj_bytes: bytes) -> bytes:
    # ELF header: 0x18 offset = e_shoff (section header table offset)
    # 0x30 offset = e_shentsize, 0x3A = e_shnum, 0x3C = e_shstrndx
    if obj_bytes[:4] != b'\x7fELF':
        raise ValueError("Not an ELF file")

    e_shoff = struct.unpack_from("<Q", obj_bytes, 0x28)[0]
    e_shentsize = struct.unpack_from("<H", obj_bytes, 0x3A)[0]
    e_shnum = struct.unpack_from("<H", obj_bytes, 0x3C)[0]
    e_shstrndx = struct.unpack_from("<H", obj_bytes, 0x3E)[0]

    # Section header string table
    shstr_off = struct.unpack_from("<Q", obj_bytes, e_shoff + e_shstrndx * e_shentsize + 0x18)[0]
    shstr_size = struct.unpack_from("<Q", obj_bytes, e_shoff + e_shstrndx * e_shentsize + 0x20)[0]
    shstr = obj_bytes[shstr_off:shstr_off+shstr_size]

    # Walk sections
    for i in range(e_shnum):
        sh_offset = e_shoff + i * e_shentsize
        name_off = struct.unpack_from("<I", obj_bytes, sh_offset)[0]
        sec_name = shstr[name_off:shstr.find(b'\x00', name_off)].decode()
        if sec_name == ".text":
            sec_off = struct.unpack_from("<Q", obj_bytes, sh_offset + 0x18)[0]
            sec_size = struct.unpack_from("<Q", obj_bytes, sh_offset + 0x20)[0]
            return obj_bytes[sec_off:sec_off+sec_size]

    raise ValueError(".text section not found")



def extract_text_section_coff(obj_bytes: bytes) -> bytes:
    # COFF header starts at 0
    num_sections = int.from_bytes(obj_bytes[2:4], "little")
    opt_header_size = int.from_bytes(obj_bytes[16:18], "little")
    section_table_off = 20 + opt_header_size

    for i in range(num_sections):
        off = section_table_off + i * 40  # each section header = 40 bytes
        name = obj_bytes[off:off+8].rstrip(b"\x00").decode()
        if name == ".text":
            sec_size = int.from_bytes(obj_bytes[off+16:off+20], "little")
            sec_off = int.from_bytes(obj_bytes[off+20:off+24], "little")
            return obj_bytes[sec_off:sec_off+sec_size]

    raise ValueError(".text section not found")