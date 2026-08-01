import os
import sys
import shutil
import subprocess
import platform

RUNTIME_DIR = os.path.join(os.path.dirname(__file__), "runtime")

RUNTIME_S       = os.path.join(RUNTIME_DIR, "runtime.s")
ARCH_TAG_FILE   = os.path.join(RUNTIME_DIR, "runtime.arch")
OS_VER_FILE     = os.path.join(RUNTIME_DIR, ".os_ver")


def current_os_ver() -> str:
    return platform.system() + " " + platform.version() + " " + platform.release()

def needs_rebuild() -> bool:
    if not os.path.exists(OS_VER_FILE):
        return True
    with open(OS_VER_FILE, "r", encoding="utf-8") as f:
        saved = f.read().strip()
    return saved != current_os_ver()

def update_os_ver() -> None:
    os.makedirs(RUNTIME_DIR, exist_ok=True)  # ensure runtime/ exists
    with open(OS_VER_FILE, "w", encoding="utf-8") as f:
        f.write(current_os_ver())

def find_compiler():
    """Try to find a usable C compiler in PATH."""
    candidates = [
        "clang", "gcc", "cc", "cl", "tcc", "icc", "clang++", "g++"
    ]
    for cc in candidates:
        if shutil.which(cc):
            return cc
    raise RuntimeError("No supported C compiler found")

def build_runtime(cc, arch):
    """Compile runtime .c files into runtime.s for the given architecture."""
    c_files = [os.path.join(RUNTIME_DIR, f)
               for f in os.listdir(RUNTIME_DIR) if f.endswith(".c")]
    if not c_files:
        raise RuntimeError("No runtime .c files found in runtime/")

    # Architecture-specific flags
    arch_flags = {
        "x64": ["-m64"],
        "x86": ["-m32"],
        "arm64": ["-march=armv8-a"]
    }.get(arch, [])

    # Determine optimization flags based on compiler
    cc_name = os.path.basename(cc).lower()
    if "clang" in cc_name:
        opt_flags = ["-Oz", "-funroll-loops"]  # Clang favors -Oz
    elif "gcc" in cc_name:
        opt_flags = ["-O1", "-fno-inline-functions","-fno-toplevel-reorder","-fkeep-inline-functions", "-fno-tree-dominator-opts"]
    else:
        opt_flags = ["-O1"]  # Default fallback

    asm_files = []
    for c_file in c_files:
        asm_out = os.path.splitext(c_file)[0] + ".s"
        cmd = [cc, "-S", "-masm=intel"] + opt_flags + arch_flags + [c_file, "-o", asm_out]
        print("Building runtime for", arch, ":", " ".join(cmd))
        subprocess.check_call(cmd)
        asm_files.append(asm_out)

    # Concatenate all .s into one runtime.s
    with open(RUNTIME_S, "w", encoding="utf-8") as out:
        for asm in asm_files:
            with open(asm, "r", encoding="utf-8") as f:
                out.write(f.read())
                out.write("\n")

    # Write arch tag
    with open(ARCH_TAG_FILE, "w", encoding="utf-8") as f:
        f.write(arch)

def ensure_runtime_s(arch):
    """Ensure runtime.s exists and matches the target architecture."""
    rebuild = False

    if not os.path.exists(RUNTIME_S):
        rebuild = True
    elif not os.path.exists(ARCH_TAG_FILE):
        rebuild = True
    elif needs_rebuild():
        rebuild = True
        update_os_ver()
    else:
        with open(ARCH_TAG_FILE, "r") as f:
            current_arch = f.read().strip()
        if current_arch != arch:
            rebuild = True

    if rebuild:
        cc = find_compiler()
        build_runtime(cc, arch)

    return RUNTIME_S

def get_runtime_s_text(arch):
    """Return the contents of runtime.s as a string, ensuring it matches the target arch."""
    ensure_runtime_s(arch)
    with open(RUNTIME_S, "r", encoding="utf-8") as f:
        return f.read()