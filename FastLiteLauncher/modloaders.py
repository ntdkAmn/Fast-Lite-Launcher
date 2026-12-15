"""
modloaders.py - Fabric and Forge support for Fast Lite Launcher.

ensure_installed() makes sure the chosen loader + Minecraft version is
installed (downloading it if needed) and returns the version id to launch.
"""
import logging
import os
import subprocess
import sys

import minecraft_launcher_lib as mll

log = logging.getLogger("fastlite.modloaders")

LOADERS = ("Vanilla", "Fabric", "Forge")


class LoaderError(Exception):
    """A clear, user-readable problem. Retrying will not fix it."""


# ----------------------------------------------------------- helpers
def _installed_ids(mc_dir):
    try:
        return [v["id"] for v in mll.utils.get_installed_versions(mc_dir)]
    except Exception:
        return []


def is_modded_id(version_id):
    """True for ids created by loaders, so they can be hidden from the version list."""
    low = version_id.lower()
    return any(k in low for k in ("fabric", "forge", "quilt", "optifine"))


def find_installed(loader, mc_version, mc_dir):
    """Return the installed version id for loader + mc_version, or None."""
    ids = _installed_ids(mc_dir)
    if loader == "Vanilla":
        return mc_version if mc_version in ids else None
    if loader == "Fabric":
        found = [i for i in ids if i.startswith("fabric-loader-") and i.endswith("-" + mc_version)]
        return sorted(found)[-1] if found else None
    if loader == "Forge":
        found = [i for i in ids if "forge" in i.lower() and i.startswith(mc_version + "-")]
        return sorted(found)[-1] if found else None
    return None


# ----------------------------------------------------------- install
def ensure_installed(loader, mc_version, mc_dir, callback=None, java=None):
    """Install if missing. Returns the version id to pass to the launch command.
    Raises LoaderError for known problems, other exceptions for network errors."""
    if loader not in LOADERS:
        raise LoaderError(f"Unknown loader: {loader}")

    existing = find_installed(loader, mc_version, mc_dir)
    if existing:
        return existing

    if loader == "Vanilla":
        mll.install.install_minecraft_version(mc_version, mc_dir, callback=callback)
        return mc_version

    if loader == "Fabric":
        try:
            supported = mll.fabric.is_minecraft_version_supported(mc_version)
        except Exception as e:
            raise LoaderError(f"Cannot reach Fabric servers: {e}")
        if not supported:
            raise LoaderError(f"Fabric does not support {mc_version}")
        mll.fabric.install_fabric(mc_version, mc_dir, callback=callback)
        vid = find_installed("Fabric", mc_version, mc_dir)
        if not vid:
            raise LoaderError("Fabric installed but the version was not found")
        return vid

    # Forge
    try:
        forge_version = mll.forge.find_forge_version(mc_version)
    except Exception as e:
        raise LoaderError(f"Cannot reach Forge servers: {e}")
    if not forge_version:
        raise LoaderError(f"No Forge build for {mc_version}")
    check = getattr(mll.forge, "supports_automatic_install", None)
    if check and not check(forge_version):
        raise LoaderError(f"Forge {forge_version} needs a manual install")
    kwargs = {"java": java} if java else {}
    mll.forge.install_forge_version(forge_version, mc_dir, callback=callback, **kwargs)
    vid = find_installed("Forge", mc_version, mc_dir)
    if not vid:
        raise LoaderError("Forge installed but the version was not found")
    return vid


# -------------------------------------------------------- mods folder
def open_mods_folder(mc_dir):
    """Create (if needed) and open the mods folder in the file manager."""
    path = os.path.join(mc_dir, "mods")
    os.makedirs(path, exist_ok=True)
    try:
        if sys.platform.startswith("win"):
            os.startfile(path)  # noqa
        elif sys.platform == "darwin":
            subprocess.Popen(["open", path])
        else:
            subprocess.Popen(["xdg-open", path])
    except Exception:
        log.exception("could not open mods folder")
    return path
