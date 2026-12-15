"""
javamanager.py - Picks the right Java for every Minecraft version.

Order of preference:
  1. Custom path from fastlite.json ("java_path"), if you set one
  2. Mojang's bundled Java runtime (downloaded automatically into .minecraft/runtime)
  3. A Java installed on your PC whose version matches what the game needs
If none work, a clear error says which Java version to install.
"""
import glob
import json
import logging
import os
import re
import shutil
import subprocess
import sys

log = logging.getLogger("fastlite.java")

_FLAGS = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
_scan_cache = None


class JavaError(Exception):
    """A clear, user-readable Java problem. Retrying will not fix it."""


# ------------------------------------------------- required version
def required_major_for(mc_version):
    """Java major version a Minecraft version needs (used when no version JSON exists yet)."""
    m = re.match(r"(\d+)\.(\d+)(?:\.(\d+))?", mc_version or "")
    if not m:
        return 21
    a, b, c = int(m.group(1)), int(m.group(2)), int(m.group(3) or 0)
    if a >= 26:
        return 25
    if a == 1:
        if b >= 21 or (b == 20 and c >= 5):
            return 21
        if b >= 17:
            return 17
        return 8
    return 21


def runtime_info(version_id, mc_dir):
    """Read (component, majorVersion) from the version JSON, following inheritsFrom."""
    vid = version_id
    for _ in range(4):
        try:
            path = os.path.join(mc_dir, "versions", vid, vid + ".json")
            with open(path, "r", encoding="utf-8") as f:
                data = json.load(f)
        except Exception:
            return None, None
        jv = data.get("javaVersion")
        if jv:
            return jv.get("component"), jv.get("majorVersion")
        vid = data.get("inheritsFrom")
        if not vid:
            break
    return None, None


# --------------------------------------------------- system scan
def java_major(exe):
    """Run 'java -version' and return the major version number, or None."""
    try:
        out = subprocess.run([exe, "-version"], capture_output=True, text=True,
                             timeout=10, creationflags=_FLAGS)
        text = (out.stderr or "") + (out.stdout or "")
        m = re.search(r'version "(\d+)(?:\.(\d+))?', text)
        if not m:
            return None
        major = int(m.group(1))
        return int(m.group(2) or 8) if major == 1 else major
    except Exception:
        return None


def _candidates():
    exe = "java.exe" if os.name == "nt" else "java"
    paths = []
    w = shutil.which("java")
    if w:
        paths.append(w)
    jh = os.environ.get("JAVA_HOME")
    if jh:
        paths.append(os.path.join(jh, "bin", exe))

    patterns = []
    if os.name == "nt":
        bases = [os.environ.get("ProgramFiles"), os.environ.get("ProgramFiles(x86)"),
                 os.environ.get("LOCALAPPDATA")]
        vendors = ["Eclipse Adoptium", "Java", "Microsoft", "Zulu", "BellSoft",
                   "Amazon Corretto", "Programs\\Eclipse Adoptium"]
        for base in filter(None, bases):
            for v in vendors:
                patterns.append(os.path.join(base, v, "*", "bin", exe))
    elif sys.platform == "darwin":
        patterns.append("/Library/Java/JavaVirtualMachines/*/Contents/Home/bin/java")
    else:
        patterns += ["/usr/lib/jvm/*/bin/java", "/opt/*/bin/java",
                     os.path.expanduser("~/.sdkman/candidates/java/*/bin/java")]
    for p in patterns:
        paths.extend(glob.glob(p))

    seen, unique = set(), []
    for p in paths:
        real = os.path.realpath(p)
        if os.path.isfile(p) and real not in seen:
            seen.add(real)
            unique.append(p)
    return unique


def scan_system(refresh=False):
    """Return {java_path: major_version} for every Java found on this PC (cached)."""
    global _scan_cache
    if _scan_cache is None or refresh:
        found = {}
        for p in _candidates():
            major = java_major(p)
            if major:
                found[p] = major
        _scan_cache = found
    return _scan_cache


def find_system_java(required):
    """Best installed Java for 'required': exact match, else the nearest newer one."""
    found = scan_system()
    for path, major in found.items():
        if major == required:
            return path, major
    newer = sorted((m, p) for p, m in found.items() if m > required)
    if newer:
        return newer[0][1], newer[0][0]
    return None


# --------------------------------------------------------- resolve
def resolve(version_id, mc_version, mc_dir, callback=None, override=""):
    """Return (java_path, description) for a ready-to-launch version."""
    if override:
        if os.path.isfile(override):
            return override, "custom Java"
        log.warning("java_path in config does not exist: %s", override)

    component, major = runtime_info(version_id, mc_dir)
    major = major or required_major_for(mc_version)

    # 1) Mojang's bundled runtime
    if component:
        try:
            import minecraft_launcher_lib as mll
            exe = mll.runtime.get_executable_path(component, mc_dir)
            if not exe:
                mll.runtime.install_jvm_runtime(component, mc_dir, callback=callback)
                exe = mll.runtime.get_executable_path(component, mc_dir)
            if exe and os.path.isfile(exe):
                return exe, f"Java {major} (bundled)"
        except Exception:
            log.exception("bundled runtime unavailable, trying system Java")

    # 2) Java installed on this PC
    hit = find_system_java(major)
    if hit:
        return hit[0], f"Java {hit[1]} (system)"

    raise JavaError(f"Java {major} not found. Install it from adoptium.net")
