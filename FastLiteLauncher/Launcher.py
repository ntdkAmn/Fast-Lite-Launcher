"""
Fast Lite Launcher
A lightweight, stable Minecraft launcher.

Files (keep them in the same folder):
    main.py                 main window  (run this one)
    modloaders.py           Fabric / Forge support
    javamanager.py          picks the right Java for each version
    accounts.py             offline account creation

Requires: pip install minecraft-launcher-lib   (optional: psutil)
"""
import json
import logging
import multiprocessing
import os
import subprocess
import sys
import threading
import tkinter as tk
from logging.handlers import RotatingFileHandler
from tkinter import messagebox, ttk

try:
    import minecraft_launcher_lib as mll
    import accounts
    import modloaders
    import javamanager
except ImportError as _e:
    _r = tk.Tk()
    _r.withdraw()
    messagebox.showerror(
        "Missing file or library",
        f"{_e}\n\nMake sure accounts.py, modloaders.py and javamanager.py are in the same folder as this file,\n"
        "and that minecraft-launcher-lib is installed\n"
        "(Thonny: Tools > Manage packages).",
    )
    sys.exit(1)

try:
    import psutil
except ImportError:
    psutil = None

# ----------------------------------------------------------------- paths
APP_NAME = "Fast Lite Launcher"
APP_DIR = os.path.dirname(os.path.abspath(__file__))
CFG_FILE = os.path.join(APP_DIR, "fastlite.json")
CACHE_FILE = os.path.join(APP_DIR, "versions_cache.json")
LOG_FILE = os.path.join(APP_DIR, "fastlite.log")
GAME_LOG = os.path.join(APP_DIR, "game.log")
MC_DIR = mll.utils.get_minecraft_directory()

logging.basicConfig(
    handlers=[RotatingFileHandler(LOG_FILE, maxBytes=500_000, backupCount=2, encoding="utf-8")],
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(message)s",
)
log = logging.getLogger("fastlite")

# ----------------------------------------------------------------- theme
BG = "#16181d"
CARD = "#1f232b"
FIELD = "#2a2f39"
FG = "#e8eaf0"
MUTED = "#8b93a5"
ACCENT = "#4ade80"
ACCENT_DK = "#22c55e"
DANGER = "#ef4444"
WARN = "#fbbf24"
THEME = {"bg": BG, "field": FIELD, "fg": FG, "muted": MUTED, "accent": ACCENT_DK, "danger": DANGER}

MODES = {
    "Light": ["-XX:+UseG1GC", "-XX:MaxGCPauseMillis=100"],
    "Balanced": ["-XX:+UseG1GC", "-XX:MaxGCPauseMillis=50", "-XX:+DisableExplicitGC"],
    "Max": ["-XX:+UseG1GC", "-XX:MaxGCPauseMillis=30", "-XX:+DisableExplicitGC",
            "-XX:+ParallelRefProcEnabled"],
}


# ------------------------------------------------------------ system info
def total_ram_gb():
    try:
        if psutil:
            return psutil.virtual_memory().total / 1024 ** 3
        if hasattr(os, "sysconf") and "SC_PHYS_PAGES" in os.sysconf_names:
            return os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES") / 1024 ** 3
        if os.name == "nt":
            import ctypes

            class MEM(ctypes.Structure):
                _fields_ = [("length", ctypes.c_ulong), ("load", ctypes.c_ulong),
                            ("total", ctypes.c_ulonglong), ("avail", ctypes.c_ulonglong),
                            ("tpage", ctypes.c_ulonglong), ("apage", ctypes.c_ulonglong),
                            ("tvirt", ctypes.c_ulonglong), ("avirt", ctypes.c_ulonglong),
                            ("ext", ctypes.c_ulonglong)]
            s = MEM()
            s.length = ctypes.sizeof(MEM)
            ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(s))
            return s.total / 1024 ** 3
    except Exception:
        log.exception("ram detection failed")
    return 8.0


TOTAL_RAM = total_ram_gb()
MAX_RAM = max(2, int(TOTAL_RAM * 0.6))  # never give the game more than 60%
AUTO_RAM = min(max(2, min(int(TOTAL_RAM // 4), 6)), MAX_RAM)

# ---------------------------------------------------------------- config
DEFAULT_CFG = {"account": "Player", "ver": "1.20.4", "ram": AUTO_RAM,
               "mode": "Balanced", "loader": "Vanilla", "java_path": ""}


def load_cfg():
    cfg = DEFAULT_CFG.copy()
    try:
        with open(CFG_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
        if isinstance(data, dict):
            if "account" not in data and "user" in data:  # old config format
                data["account"] = data["user"]
            cfg.update({k: data[k] for k in DEFAULT_CFG if k in data})
    except FileNotFoundError:
        pass
    except Exception:
        log.exception("bad config, using defaults")
    try:
        cfg["ram"] = max(1, min(int(cfg["ram"]), MAX_RAM))
    except Exception:
        cfg["ram"] = AUTO_RAM
    if cfg["mode"] not in MODES:
        cfg["mode"] = "Balanced"
    if cfg["loader"] not in modloaders.LOADERS:
        cfg["loader"] = "Vanilla"
    cfg["java_path"] = str(cfg.get("java_path") or "")
    return cfg


def save_json(path, data):
    """Atomic write so a crash can never corrupt the file."""
    tmp = path + ".tmp"
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2, ensure_ascii=False)
        os.replace(tmp, path)
    except Exception:
        log.exception("save failed: %s", path)


# --------------------------------------------------------------- helpers
def jvm_args(ram, mode):
    cores = multiprocessing.cpu_count() or 2
    gc = max(2, cores // 2)
    args = [f"-Xmx{ram}G", f"-Xms{min(ram, 2)}G",
            f"-XX:ParallelGCThreads={gc}", f"-XX:ConcGCThreads={max(1, gc // 2)}"]
    return args + MODES[mode]


def base_versions():
    """Installed vanilla versions (loader-made ids are hidden; use the Loader box)."""
    try:
        return [v["id"] for v in mll.utils.get_installed_versions(MC_DIR)
                if not modloaders.is_modded_id(v["id"])]
    except Exception:
        return []


def online_releases():
    try:
        ids = [v["id"] for v in mll.utils.get_version_list() if v["type"] == "release"]
        save_json(CACHE_FILE, ids)
        return ids
    except Exception:
        log.warning("version list offline, using cache")
        try:
            with open(CACHE_FILE, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            return []


# ------------------------------------------------------------------- app
class Launcher:
    def __init__(self):
        try:
            import ctypes
            ctypes.windll.shcore.SetProcessDpiAwareness(1)
        except Exception:
            pass

        self.cfg = load_cfg()
        self.proc = None
        self.busy = False

        names = accounts.ensure_default(self.cfg["account"])
        start = self.cfg["account"] if self.cfg["account"] in names else accounts.get_last()

        self.root = tk.Tk()
        self.root.title(APP_NAME)
        self.center_window(560, 780)
        self.root.resizable(True, True)
        self.root.configure(bg=BG)
        self.root.protocol("WM_DELETE_WINDOW", self.on_close)

        self.account = tk.StringVar(value=start)
        self.ver = tk.StringVar(value=self.cfg["ver"])
        self.loader = tk.StringVar(value=self.cfg["loader"])
        self.ram = tk.IntVar(value=self.cfg["ram"])
        self.mode = tk.StringVar(value=self.cfg["mode"])

        self.style()
        self.build()
        threading.Thread(target=self.load_versions, daemon=True).start()

    # ----------------------------------------------------------- window
    def center_window(self, w, h):
        """Open a large window centered on screen (shrinks on small screens)."""
        sw, sh = self.root.winfo_screenwidth(), self.root.winfo_screenheight()
        w, h = min(w, sw - 40), min(h, sh - 80)
        x, y = (sw - w) // 2, max(0, (sh - h) // 2 - 20)
        self.root.geometry(f"{w}x{h}+{x}+{y}")
        self.root.minsize(min(460, w), min(680, h))

    # ---------------------------------------------------------- styling
    def style(self):
        s = ttk.Style(self.root)
        s.theme_use("clam")
        s.configure("TFrame", background=CARD)
        s.configure("TLabel", background=CARD, foreground=MUTED, font=("Segoe UI", 10))
        s.configure("TCombobox", fieldbackground=FIELD, background=FIELD, foreground=FG,
                    arrowcolor=FG, bordercolor=FIELD, lightcolor=FIELD, darkcolor=FIELD,
                    padding=9)
        s.map("TCombobox", fieldbackground=[("readonly", FIELD)],
              foreground=[("readonly", FG)])
        self.root.option_add("*TCombobox*Listbox.background", FIELD)
        self.root.option_add("*TCombobox*Listbox.foreground", FG)
        self.root.option_add("*TCombobox*Listbox.selectBackground", ACCENT_DK)
        s.configure("Horizontal.TProgressbar", troughcolor=FIELD, background=ACCENT,
                    bordercolor=FIELD, lightcolor=ACCENT, darkcolor=ACCENT, thickness=10)
        s.configure("Horizontal.TScale", background=CARD, troughcolor=FIELD)

    def small_btn(self, parent, text, cmd, fg=FG):
        return tk.Button(parent, text=text, bg=FIELD, fg=fg, relief="flat", width=3,
                         font=("Segoe UI", 12, "bold"), cursor="hand2",
                         activebackground=FIELD, activeforeground=fg, command=cmd)

    # --------------------------------------------------------------- UI
    def build(self):
        tk.Label(self.root, text="FAST LITE", bg=BG, fg=ACCENT,
                 font=("Segoe UI", 30, "bold")).pack(pady=(26, 0))
        tk.Label(self.root, text="L A U N C H E R", bg=BG, fg=MUTED,
                 font=("Segoe UI", 10)).pack(pady=(0, 18))

        card = ttk.Frame(self.root, padding=26)
        card.pack(fill="x", padx=36)

        # account
        ttk.Label(card, text="ACCOUNT (OFFLINE)").pack(anchor="w")
        arow = ttk.Frame(card)
        arow.pack(fill="x", pady=(2, 10))
        self.acc_box = ttk.Combobox(arow, textvariable=self.account,
                                    values=accounts.list_names(), state="readonly")
        self.acc_box.pack(side="left", fill="x", expand=True)
        self.small_btn(arow, "+", self.new_account, ACCENT).pack(side="left", padx=(6, 0), fill="y")
        self.small_btn(arow, "x", self.del_account, DANGER).pack(side="left", padx=(4, 0), fill="y")

        # version
        ttk.Label(card, text="VERSION").pack(anchor="w")
        vals = list(dict.fromkeys([self.cfg["ver"]] + base_versions()))
        self.box = ttk.Combobox(card, textvariable=self.ver, values=vals)
        self.box.pack(fill="x", pady=(2, 10))

        # loader + mode side by side
        row2 = ttk.Frame(card)
        row2.pack(fill="x", pady=(0, 10))
        row2.columnconfigure(0, weight=1)
        row2.columnconfigure(1, weight=1)
        left = ttk.Frame(row2)
        left.grid(row=0, column=0, sticky="ew", padx=(0, 5))
        ttk.Label(left, text="LOADER").pack(anchor="w")
        ttk.Combobox(left, textvariable=self.loader, values=list(modloaders.LOADERS),
                     state="readonly").pack(fill="x", pady=(2, 0))
        right = ttk.Frame(row2)
        right.grid(row=0, column=1, sticky="ew", padx=(5, 0))
        ttk.Label(right, text="PERFORMANCE").pack(anchor="w")
        ttk.Combobox(right, textvariable=self.mode, values=list(MODES),
                     state="readonly").pack(fill="x", pady=(2, 0))

        # ram
        row = ttk.Frame(card)
        row.pack(fill="x")
        ttk.Label(row, text="RAM").pack(side="left")
        self.ram_lbl = ttk.Label(row, text=f"{self.ram.get()} GB")
        self.ram_lbl.pack(side="right")
        ttk.Scale(card, from_=1, to=MAX_RAM, variable=self.ram,
                  command=self.on_ram).pack(fill="x", pady=(2, 0))
        ttk.Label(card, text=f"System: {TOTAL_RAM:.0f} GB  |  Max allowed: {MAX_RAM} GB"
                  ).pack(anchor="w")

        self.bar = ttk.Progressbar(self.root, mode="determinate")
        self.bar.pack(fill="x", padx=36, pady=(22, 6))
        self.status = tk.Label(self.root, text="Ready", bg=BG, fg=MUTED, font=("Segoe UI", 10))
        self.status.pack()

        self.btn = tk.Button(self.root, text="PLAY", font=("Segoe UI", 15, "bold"),
                             bg=ACCENT_DK, fg="white", activebackground=ACCENT,
                             activeforeground="white", relief="flat", cursor="hand2",
                             pady=12, command=self.on_play)
        self.btn.pack(fill="x", padx=36, pady=(16, 8))

        bottom = tk.Frame(self.root, bg=BG)
        bottom.pack()
        self.stop = tk.Button(bottom, text="Stop game", font=("Segoe UI", 9), bg=BG, fg=DANGER,
                              relief="flat", cursor="hand2", activebackground=BG,
                              activeforeground=DANGER, state="disabled", command=self.stop_game)
        self.stop.pack(side="left", padx=8)
        tk.Button(bottom, text="Mods folder", font=("Segoe UI", 9), bg=BG, fg=MUTED,
                  relief="flat", cursor="hand2", activebackground=BG, activeforeground=FG,
                  command=lambda: modloaders.open_mods_folder(MC_DIR)).pack(side="left", padx=8)

    def on_ram(self, _=None):
        v = max(1, min(round(float(self.ram.get())), MAX_RAM))
        self.ram.set(v)
        self.ram_lbl.config(text=f"{v} GB")

    # ---------------------------------------------------------- accounts
    def refresh_accounts(self, select=None):
        names = accounts.list_names()
        self.acc_box.config(values=names)
        pick = select if select in names else (accounts.get_last() or (names[0] if names else ""))
        self.account.set(pick)

    def new_account(self):
        def created(name):
            self.refresh_accounts(select=name)
            self.set_status(f"Account '{name}' created", ACCENT)
        accounts.open_create_dialog(self.root, on_created=created, colors=THEME)

    def del_account(self):
        name = self.account.get()
        if not name:
            return
        if not messagebox.askyesno(APP_NAME, f"Delete account '{name}'?\n"
                                   "(Worlds on disk are not deleted.)"):
            return
        try:
            accounts.delete_account(name)
        except ValueError as e:
            self.set_status(str(e), WARN)
            return
        self.refresh_accounts()
        self.set_status(f"Account '{name}' deleted", MUTED)

    # ---------------------------------------------------------- helpers
    def ui(self, fn):
        try:
            self.root.after(0, fn)
        except Exception:
            pass

    def set_status(self, text, color=MUTED):
        self.ui(lambda: self.status.config(text=str(text)[:60], fg=color))

    def set_progress(self, value):
        self.ui(lambda: self.bar.config(value=value))

    def set_busy(self, busy):
        self.busy = busy
        self.ui(lambda: self.btn.config(state="disabled" if busy else "normal",
                                        bg="#374151" if busy else ACCENT_DK))

    def load_versions(self):
        vers = list(dict.fromkeys(base_versions() + online_releases()))
        if vers:
            self.ui(lambda: self.box.config(values=vers))
        else:
            self.set_status("Offline: showing installed versions only", WARN)

    # ------------------------------------------------------------- play
    def on_play(self):
        if self.busy:
            return
        name = self.account.get().strip()
        version = self.ver.get().strip()
        if name not in accounts.list_names():
            self.set_status("Create an account first (+)", DANGER)
            return
        if not version:
            self.set_status("Choose a version first", DANGER)
            return

        ram, mode, loader = int(self.ram.get()), self.mode.get(), self.loader.get()
        accounts.set_last(name)
        save_json(CFG_FILE, {"account": name, "ver": version, "ram": ram,
                             "mode": mode, "loader": loader,
                             "java_path": self.cfg.get("java_path", "")})
        self.set_busy(True)
        threading.Thread(target=self.run_game, args=(name, version, loader, ram, mode),
                         daemon=True).start()

    def make_cb(self):
        state = {"max": 1}
        return {
            "setStatus": lambda t: self.set_status(t),
            "setMax": lambda m: state.update(max=m or 1),
            "setProgress": lambda p: self.set_progress(p / state["max"] * 100),
        }

    def install(self, loader, version, cb):
        override = self.cfg.get("java_path", "")
        last = None
        for attempt in range(1, 4):
            try:
                self.set_status(f"Preparing {loader} {version} ({attempt}/3)...")
                if loader == "Forge":
                    # Forge's installer needs Java: install vanilla first to get its runtime
                    modloaders.ensure_installed("Vanilla", version, MC_DIR, callback=cb)
                    java, _ = javamanager.resolve(version, version, MC_DIR, cb, override)
                    return modloaders.ensure_installed("Forge", version, MC_DIR,
                                                       callback=cb, java=java)
                return modloaders.ensure_installed(loader, version, MC_DIR, callback=cb)
            except (modloaders.LoaderError, javamanager.JavaError):
                raise  # clear problem, retrying will not help
            except Exception as e:
                last = e
                log.exception("install attempt %s failed", attempt)
        raise RuntimeError(f"Download failed: {last}")

    def run_game(self, name, version, loader, ram, mode):
        try:
            self.set_progress(0)
            cb = self.make_cb()
            version_id = self.install(loader, version, cb)

            self.set_status("Checking Java...")
            java, java_desc = javamanager.resolve(version_id, version, MC_DIR, cb,
                                                  self.cfg.get("java_path", ""))
            self.set_progress(100)

            cmd = mll.command.get_minecraft_command(version_id, MC_DIR, {
                "username": name,
                "uuid": accounts.offline_uuid(name),
                "token": "",
                "executablePath": java,
                "jvmArguments": jvm_args(ram, mode),
            })
            self.set_status("Starting game...", ACCENT)
            flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
            with open(GAME_LOG, "w", encoding="utf-8", errors="replace") as out:
                self.proc = subprocess.Popen(cmd, cwd=MC_DIR, stdout=out,
                                             stderr=subprocess.STDOUT, creationflags=flags)
                self.ui(lambda: self.stop.config(state="normal"))
                self.set_status(f"Running {loader} {version} | {java_desc}", ACCENT)
                code = self.proc.wait()

            if code == 0:
                self.set_status("Game closed", MUTED)
            else:
                log.error("game exited with code %s", code)
                self.set_status(f"Game stopped (code {code}). See game.log", DANGER)
        except Exception as e:
            log.exception("launch failed")
            self.set_status(f"Error: {e}", DANGER)
        finally:
            self.proc = None
            self.set_progress(0)
            self.ui(lambda: self.stop.config(state="disabled"))
            self.set_busy(False)

    # ------------------------------------------------------------- stop
    def stop_game(self):
        p = self.proc
        if p and p.poll() is None:
            p.terminate()

    def on_close(self):
        if self.proc and self.proc.poll() is None:
            if not messagebox.askyesno(APP_NAME, "The game is running. Close it and exit?"):
                return
            self.stop_game()
        self.root.destroy()

    def run(self):
        self.root.mainloop()


if __name__ == "__main__":
    try:
        Launcher().run()
    except Exception:
        log.exception("fatal")
        raise
