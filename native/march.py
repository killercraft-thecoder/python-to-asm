import platform

def march():
    raw_arch = platform.machine().lower()

    # Normalize to general architecture categories
    if raw_arch in ['x86_64', 'amd64']:
        return 'x64'
    elif raw_arch in ['i386', 'i686', 'x86']:
        return 'x86'
    elif raw_arch in ['arm64', 'aarch64']:
        return 'arm64'
    else:
        return raw_arch  # fallback to raw value if unknown