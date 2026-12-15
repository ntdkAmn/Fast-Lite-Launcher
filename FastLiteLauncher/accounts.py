"""
accounts.py - Offline account feature for Fast Lite Launcher.

Handles creating, listing and deleting offline accounts, plus a small
"New account" dialog. Accounts are stored in accounts.json next to this file.
No dependency on minecraft-launcher-lib.
"""
import hashlib
import json
import logging
import os
import re
import time
import tkinter as tk
import uuid

log = logging.getLogger("fastlite.accounts")

APP_DIR = os.path.dirname(os.path.abspath(__file__))
ACCOUNTS_FILE = os.path.join(APP_DIR, "accounts.json")
NAME_RE = re.compile(r"[A-Za-z0-9_]{3,16}")


# ------------------------------------------------------------ basics
def valid_name(name):
    """Minecraft rule: 3-16 characters, letters, numbers or underscore."""
    return NAME_RE.fullmatch(name or "") is not None


def offline_uuid(name):
    """Same UUID every time for the same name (matches vanilla offline mode),
    so worlds, inventory and stats stay attached to the account."""
    h = bytearray(hashlib.md5(f"OfflinePlayer:{name}".encode("utf-8")).digest())
    h[6] = (h[6] & 0x0F) | 0x30
    h[8] = (h[8] & 0x3F) | 0x80
    return str(uuid.UUID(bytes=bytes(h)))


# ----------------------------------------------------------- storage
def _load():
    try:
        with open(ACCOUNTS_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
        accounts = [a for a in data.get("accounts", [])
                    if isinstance(a, dict) and valid_name(a.get("name", ""))]
        return accounts, data.get("last")
    except FileNotFoundError:
        return [], None
    except Exception:
        log.exception("accounts file unreadable")
        return [], None


def _save(accounts, last):
    tmp = ACCOUNTS_FILE + ".tmp"
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump({"accounts": accounts, "last": last}, f, indent=2, ensure_ascii=False)
        os.replace(tmp, ACCOUNTS_FILE)
    except Exception:
        log.exception("could not save accounts")
        raise


# --------------------------------------------------------------- API
def list_names():
    return [a["name"] for a in _load()[0]]


def get_last():
    names = list_names()
    last = _load()[1]
    return last if last in names else (names[0] if names else None)


def set_last(name):
    accounts, _ = _load()
    if any(a["name"] == name for a in accounts):
        _save(accounts, name)


def create_account(name):
    """Create an offline account. Raises ValueError with a readable message."""
    name = (name or "").strip()
    if not valid_name(name):
        raise ValueError("Use 3-16 letters, numbers or _")
    accounts, _ = _load()
    if any(a["name"].lower() == name.lower() for a in accounts):
        raise ValueError("This account already exists")
    accounts.append({"name": name, "uuid": offline_uuid(name), "created": int(time.time())})
    _save(accounts, name)
    return name


def delete_account(name):
    """Delete an account. The last remaining account cannot be deleted."""
    accounts, last = _load()
    if len(accounts) <= 1:
        raise ValueError("Keep at least one account")
    accounts = [a for a in accounts if a["name"] != name]
    if last == name:
        last = accounts[0]["name"]
    _save(accounts, last)


def ensure_default(preferred="Player"):
    """Make sure at least one account exists. Returns the list of names."""
    if not list_names():
        create_account(preferred if valid_name(preferred) else "Player")
    return list_names()


# ------------------------------------------------------------ dialog
def open_create_dialog(parent, on_created=None, colors=None):
    """Small popup to create an account. on_created(name) is called on success."""
    c = {"bg": "#16181d", "field": "#2a2f39", "fg": "#e8eaf0", "muted": "#8b93a5",
         "accent": "#22c55e", "danger": "#ef4444"}
    if colors:
        c.update(colors)

    win = tk.Toplevel(parent)
    win.title("New offline account")
    win.configure(bg=c["bg"])
    win.resizable(False, False)
    win.transient(parent)
    win.geometry(f"320x220+{parent.winfo_rootx() + 30}+{parent.winfo_rooty() + 80}")

    tk.Label(win, text="Create offline account", bg=c["bg"], fg=c["fg"],
             font=("Segoe UI", 12, "bold")).pack(pady=(16, 2))
    tk.Label(win, text="3-16 letters, numbers or _", bg=c["bg"], fg=c["muted"],
             font=("Segoe UI", 9)).pack()

    var = tk.StringVar()
    entry = tk.Entry(win, textvariable=var, bg=c["field"], fg=c["fg"],
                     insertbackground=c["fg"], relief="flat", justify="center",
                     font=("Segoe UI", 12))
    entry.pack(fill="x", padx=30, pady=(12, 4), ipady=6)

    info = tk.Label(win, text="", bg=c["bg"], fg=c["muted"], font=("Segoe UI", 8))
    info.pack()

    def on_type(*_):
        n = var.get().strip()
        if not n:
            info.config(text="", fg=c["muted"])
        elif valid_name(n):
            info.config(text=f"UUID: {offline_uuid(n)[:23]}...", fg=c["muted"])
        else:
            info.config(text="Invalid name", fg=c["danger"])

    def submit(_=None):
        try:
            name = create_account(var.get())
        except ValueError as e:
            info.config(text=str(e), fg=c["danger"])
            return
        except Exception:
            info.config(text="Could not save account", fg=c["danger"])
            return
        win.destroy()
        if on_created:
            on_created(name)

    var.trace_add("write", on_type)
    tk.Button(win, text="Create", bg=c["accent"], fg="white", relief="flat",
              font=("Segoe UI", 10, "bold"), cursor="hand2", width=14, pady=4,
              command=submit).pack(pady=14)

    entry.bind("<Return>", submit)
    win.bind("<Escape>", lambda _e: win.destroy())
    entry.focus_set()
    try:
        win.grab_set()
    except Exception:
        pass
