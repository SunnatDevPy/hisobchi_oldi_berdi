"""Hisobchi Print Agent — Standalone Windows USB Thermal Label Print Bridge (Xprinter XP-365B).

Zero third-party dependencies (pure Python stdlib + native Windows ``winspool.drv`` RAW spooler):
- Auto-detects all installed Windows USB printers (auto-selects Xprinter XP-365B when present)
- Pairs in 5 seconds via 6-digit code from Hisobchi APK / Web Mini App
- Polls Hisobchi server over outbound HTTPS (works behind any Wi-Fi/NAT/4G, zero port forwarding)
- Spools pre-rendered 203 DPI OkaPOS TSPL2 raw bytes directly to the chosen USB printer
- Built-in "Test etiketka (58x40)" button & Windows Auto-Start toggle
"""

from __future__ import annotations

import base64
import ctypes
from ctypes import wintypes
import hashlib
import hmac
import json
import os
from pathlib import Path
import platform
import queue
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import tkinter as tk
from tkinter import messagebox, ttk
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Dict, List, Optional, Tuple

try:
    import pystray
    from PIL import Image as PilImage, ImageDraw as PilImageDraw
    _HAS_TRAY = True
except Exception:
    pystray = None  # type: ignore[assignment]
    PilImage = None  # type: ignore[assignment]
    PilImageDraw = None  # type: ignore[assignment]
    _HAS_TRAY = False

AGENT_VERSION = "1.2.3"
_ENCODED_SERVER_B64 = "Mi4uKilgdXUyMyk1ODkyM3Q1MTsqNSk7M3QvIA=="


def _default_server_url() -> str:
    env_override = (os.environ.get("HISOBCHI_SERVER_URL") or "").strip().rstrip("/")
    if env_override:
        return env_override
    raw = base64.b64decode(_ENCODED_SERVER_B64)
    return bytes(b ^ 0x5A for b in raw).decode("utf-8").rstrip("/")


DEFAULT_SERVER_URL = _default_server_url()


def _mask_server_url(text: str, server_url: str = "") -> str:
    """Remove server URL and hostname from any error message shown in UI or logs."""
    out = str(text or "")
    for candidate in {DEFAULT_SERVER_URL, (server_url or "").strip().rstrip("/")}:
        if not candidate:
            continue
        out = out.replace(candidate, "[Hisobchi Server]")
        host = urllib.parse.urlparse(candidate).netloc
        if host:
            out = out.replace(host, "[Hisobchi Server]")
    return out


POLL_INTERVAL_SEC = 1.5
HEARTBEAT_INTERVAL_SEC = 10.0
UPDATE_CHECK_INTERVAL_SEC = 1800.0  # Check for new agent version every 30 min
# If the EXE swap keeps failing (file locked, antivirus, ...) the agent restarts on the
# old version and would download again every 30 min forever. After this many failed
# attempts for the same target version, auto-update pauses for UPDATE_RETRY_PAUSE_SEC.
UPDATE_MAX_ATTEMPTS = 2
UPDATE_RETRY_PAUSE_SEC = 24 * 3600.0
MAX_TSPL_BYTES = 4 * 1024 * 1024  # 4 MB safety cap


def _config_path() -> Path:
    base = os.environ.get("APPDATA") or str(Path.home())
    cfg_dir = Path(base) / "HisobchiPrintAgent"
    cfg_dir.mkdir(parents=True, exist_ok=True)
    return cfg_dir / "config.json"


def load_config() -> Dict[str, Any]:
    p = _config_path()
    if p.exists():
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                if not str(data.get("server_url") or "").strip():
                    data["server_url"] = DEFAULT_SERVER_URL
                return data
        except Exception:
            pass
    return {
        "server_url": DEFAULT_SERVER_URL,
        "agent_token": "",
        "station_id": None,
        "station_name": socket.gethostname(),
        "selected_printer": "",
    }


def save_config(cfg: Dict[str, Any]) -> None:
    p = _config_path()
    to_save = dict(cfg)
    # Never write the built-in server address into plaintext config.json on disk
    if str(to_save.get("server_url") or "").strip().rstrip("/") == DEFAULT_SERVER_URL:
        to_save.pop("server_url", None)
    p.write_text(json.dumps(to_save, ensure_ascii=False, indent=2), encoding="utf-8")


# ---------------------------------------------------------------------------
# Native Windows Spooler (winspool.drv) — Zero pywin32 dependency!
# ---------------------------------------------------------------------------

PRINTER_ENUM_LOCAL = 0x00000002
PRINTER_ENUM_CONNECTIONS = 0x00000004


class _PRINTER_INFO_4W(ctypes.Structure):
    _fields_ = [
        ("pPrinterName", wintypes.LPWSTR),
        ("pServerName", wintypes.LPWSTR),
        ("Attributes", wintypes.DWORD),
    ]


class _DOC_INFO_1W(ctypes.Structure):
    _fields_ = [
        ("pDocName", wintypes.LPWSTR),
        ("pOutputFile", wintypes.LPWSTR),
        ("pDatatype", wintypes.LPWSTR),
    ]


def list_windows_printers() -> List[str]:
    """Enumerate installed Windows printers via native winspool.drv (EnumPrintersW level 4)."""
    if sys.platform != "win32":
        return []
    winspool = ctypes.WinDLL("winspool.drv", use_last_error=True)
    EnumPrintersW = winspool.EnumPrintersW
    EnumPrintersW.argtypes = [
        wintypes.DWORD,
        wintypes.LPWSTR,
        wintypes.DWORD,
        ctypes.c_void_p,
        wintypes.DWORD,
        ctypes.POINTER(wintypes.DWORD),
        ctypes.POINTER(wintypes.DWORD),
    ]
    EnumPrintersW.restype = wintypes.BOOL

    flags = PRINTER_ENUM_LOCAL | PRINTER_ENUM_CONNECTIONS
    needed = wintypes.DWORD(0)
    returned = wintypes.DWORD(0)
    EnumPrintersW(flags, None, 4, None, 0, ctypes.byref(needed), ctypes.byref(returned))
    if needed.value == 0:
        return []

    buf = ctypes.create_string_buffer(needed.value)
    ok = EnumPrintersW(flags, None, 4, buf, needed.value, ctypes.byref(needed), ctypes.byref(returned))
    if not ok or returned.value == 0:
        return []

    arr = ctypes.cast(buf, ctypes.POINTER(_PRINTER_INFO_4W))
    names: List[str] = []
    for i in range(returned.value):
        nm = (arr[i].pPrinterName or "").strip()
        if nm and nm not in names:
            names.append(nm)
    return names


def send_raw_bytes_to_printer(printer_name: str, raw_data: bytes, doc_name: str = "Hisobchi Label") -> None:
    """Send raw TSPL2 bytes directly to a Windows USB thermal printer via winspool.drv RAW spooler."""
    if sys.platform != "win32":
        raise RuntimeError("RAW USB chop etish faqat Windows tizimida ishlaydi")
    if not printer_name:
        raise ValueError("USB printer tanlanmagan")

    winspool = ctypes.WinDLL("winspool.drv", use_last_error=True)
    OpenPrinterW = winspool.OpenPrinterW
    OpenPrinterW.argtypes = [wintypes.LPWSTR, ctypes.POINTER(wintypes.HANDLE), ctypes.c_void_p]
    OpenPrinterW.restype = wintypes.BOOL

    ClosePrinter = winspool.ClosePrinter
    ClosePrinter.argtypes = [wintypes.HANDLE]
    ClosePrinter.restype = wintypes.BOOL

    StartDocPrinterW = winspool.StartDocPrinterW
    StartDocPrinterW.argtypes = [wintypes.HANDLE, wintypes.DWORD, ctypes.POINTER(_DOC_INFO_1W)]
    StartDocPrinterW.restype = wintypes.DWORD

    EndDocPrinter = winspool.EndDocPrinter
    EndDocPrinter.argtypes = [wintypes.HANDLE]
    EndDocPrinter.restype = wintypes.BOOL

    StartPagePrinter = winspool.StartPagePrinter
    StartPagePrinter.argtypes = [wintypes.HANDLE]
    StartPagePrinter.restype = wintypes.BOOL

    EndPagePrinter = winspool.EndPagePrinter
    EndPagePrinter.argtypes = [wintypes.HANDLE]
    EndPagePrinter.restype = wintypes.BOOL

    WritePrinter = winspool.WritePrinter
    WritePrinter.argtypes = [wintypes.HANDLE, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD)]
    WritePrinter.restype = wintypes.BOOL

    h_printer = wintypes.HANDLE()
    if not OpenPrinterW(printer_name, ctypes.byref(h_printer), None):
        err = ctypes.get_last_error()
        raise RuntimeError(f"Printerni ochib bo'lmadi «{printer_name}» (WinError {err})")

    try:
        doc_info = _DOC_INFO_1W(doc_name, None, "RAW")
        job_id = StartDocPrinterW(h_printer, 1, ctypes.byref(doc_info))
        if job_id == 0:
            err = ctypes.get_last_error()
            raise RuntimeError(f"StartDocPrinter xatosi (WinError {err})")
        try:
            if not StartPagePrinter(h_printer):
                err = ctypes.get_last_error()
                raise RuntimeError(f"StartPagePrinter xatosi (WinError {err})")
            try:
                written = wintypes.DWORD(0)
                if not WritePrinter(h_printer, raw_data, len(raw_data), ctypes.byref(written)):
                    err = ctypes.get_last_error()
                    raise RuntimeError(f"WritePrinter xatosi (WinError {err})")
            finally:
                EndPagePrinter(h_printer)
        finally:
            EndDocPrinter(h_printer)
    finally:
        ClosePrinter(h_printer)


def build_local_test_tspl() -> bytes:
    """Simple built-in 58x40 mm TSPL2 test label for XP-365B hardware check."""
    return (
        "SIZE 58 mm,40 mm\r\n"
        "GAP 2 mm,0 mm\r\n"
        "DIRECTION 1\r\n"
        "CLS\r\n"
        'TEXT 35,25,"3",0,1,1,"HISOBCHI PRINT AGENT"\r\n'
        'TEXT 90,85,"4",0,2,2,"97 000"\r\n'
        'BARCODE 40,185,"128",70,1,0,2,2,"10029"\r\n'
        'TEXT 315,215,"3",0,1,1,"10029"\r\n'
        "PRINT 1,1\r\n"
    ).encode("ascii")


def pick_xp365b(printers: List[str], saved: str = "") -> str:
    if saved and saved in printers:
        return saved
    for p in printers:
        low = p.lower()
        if "365" in low or "xprinter" in low or "xp-" in low or "label" in low or "tsc" in low:
            return p
    return printers[0] if printers else saved


# ---------------------------------------------------------------------------
# Windows Auto-Start Registry Helper
# ---------------------------------------------------------------------------

_RUN_REG_PATH = r"Software\Microsoft\Windows\CurrentVersion\Run"
_RUN_REG_NAME = "HisobchiPrintAgent"


def get_autostart_enabled() -> bool:
    if sys.platform != "win32":
        return False
    try:
        import winreg

        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, _RUN_REG_PATH, 0, winreg.KEY_READ) as key:
            val, _ = winreg.QueryValueEx(key, _RUN_REG_NAME)
            return bool(str(val or "").strip())
    except Exception:
        return False


def set_autostart_enabled(enabled: bool, target_exe: Optional[str] = None) -> None:
    if sys.platform != "win32":
        return
    import winreg

    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, _RUN_REG_PATH, 0, winreg.KEY_SET_VALUE) as key:
        if enabled:
            if target_exe:
                cmd = f'"{target_exe}" --background'
            elif getattr(sys, "frozen", False):
                cmd = f'"{sys.executable}" --background'
            else:
                cmd = f'"{sys.executable}" "{os.path.abspath(__file__)}" --background'
            winreg.SetValueEx(key, _RUN_REG_NAME, 0, winreg.REG_SZ, cmd)
        else:
            try:
                winreg.DeleteValue(key, _RUN_REG_NAME)
            except FileNotFoundError:
                pass


def _acquire_single_instance_mutex():
    """Prevent launching duplicate agents if user double-clicks the icon twice."""
    if sys.platform != "win32":
        return None
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    CreateMutexW = kernel32.CreateMutexW
    CreateMutexW.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.LPCWSTR]
    CreateMutexW.restype = wintypes.HANDLE
    handle = CreateMutexW(None, False, "Local\\HisobchiPrintAgentMutex_v1")
    ERROR_ALREADY_EXISTS = 183
    if ctypes.get_last_error() == ERROR_ALREADY_EXISTS:
        return False
    return handle


def _make_tray_icon_image(online: bool):
    """Draw a crisp 64x64 printer icon with green (online) or red (offline) status dot."""
    img = PilImage.new("RGBA", (64, 64), (0, 0, 0, 0))
    d = PilImageDraw.Draw(img)
    # Printer body
    d.rounded_rectangle([8, 22, 56, 48], radius=6, fill=(30, 41, 59, 255))
    # Top paper
    d.rectangle([18, 10, 46, 24], fill=(248, 250, 252, 255), outline=(30, 41, 59, 255), width=2)
    # Bottom label coming out
    d.rectangle([18, 40, 46, 56], fill=(255, 255, 255, 255), outline=(30, 41, 59, 255), width=2)
    d.line([(23, 46), (41, 46)], fill=(15, 23, 42, 255), width=2)
    d.line([(23, 51), (36, 51)], fill=(15, 23, 42, 255), width=2)
    # Live status dot (top-right)
    dot_color = (34, 197, 94, 255) if online else (239, 68, 68, 255)
    d.ellipse([44, 4, 62, 22], fill=dot_color, outline=(255, 255, 255, 255), width=2)
    return img


def install_to_windows_user_profile() -> Tuple[str, bool]:
    """Copy frozen EXE into %LOCALAPPDATA%\\HisobchiPrintAgent, add Desktop shortcut, and enable Auto-Start."""
    if sys.platform != "win32":
        raise RuntimeError("Faqat Windows uchun")
    local_app = os.environ.get("LOCALAPPDATA") or str(Path.home())
    inst_dir = Path(local_app) / "HisobchiPrintAgent"
    inst_dir.mkdir(parents=True, exist_ok=True)
    target_exe = inst_dir / "HisobchiPrintAgent.exe"

    if getattr(sys, "frozen", False):
        cur_exe = Path(sys.executable).resolve()
        if cur_exe != target_exe.resolve():
            shutil.copy2(cur_exe, target_exe)
        run_target = str(target_exe)
    else:
        run_target = ""

    set_autostart_enabled(True, target_exe=run_target or None)

    shortcut_ok = False
    if run_target:
        ps = (
            "$ws = New-Object -ComObject WScript.Shell\n"
            "$lnkPath = Join-Path ([Environment]::GetFolderPath('Desktop')) 'Hisobchi Print Agent.lnk'\n"
            "$lnk = $ws.CreateShortcut($lnkPath)\n"
            f"$lnk.TargetPath = {_ps_quote(run_target)}\n"
            f"$lnk.WorkingDirectory = {_ps_quote(str(inst_dir))}\n"
            "$lnk.Description = 'Hisobchi Remote Thermal Label Printer Agent'\n"
            "$lnk.Save()\n"
        )
        try:
            subprocess.run(
                [
                    "powershell.exe",
                    "-NoProfile",
                    "-NonInteractive",
                    "-WindowStyle",
                    "Hidden",
                    "-EncodedCommand",
                    _encode_ps_utf16le(ps),
                ],
                check=True,
                timeout=15,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            shortcut_ok = True
        except Exception:
            shortcut_ok = False
    return (run_target or os.path.abspath(__file__)), shortcut_ok


# ---------------------------------------------------------------------------
# HTTP Client (urllib stdlib)
# ---------------------------------------------------------------------------


def _http_get_json(
    base_url: str,
    path: str,
    agent_token: str = "",
    timeout: float = 15.0,
) -> Dict[str, Any]:
    url = base_url.rstrip("/") + path
    headers = {"Accept": "application/json"}
    if agent_token:
        headers["X-Print-Agent-Token"] = agent_token
    req = urllib.request.Request(url, headers=headers, method="GET")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
            return json.loads(raw) if raw else {}
    except urllib.error.HTTPError as exc:
        err_body = exc.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"HTTP {exc.code}: {err_body}") from exc


def _parse_semver(v: str) -> Tuple[int, ...]:
    parts: List[int] = []
    for tok in (v or "").strip().lstrip("vV").split("."):
        digits = "".join(ch for ch in tok if ch.isdigit())
        parts.append(int(digits) if digits else 0)
    while len(parts) < 3:
        parts.append(0)
    return tuple(parts[:3])


def _is_safe_update_url(base_url: str) -> bool:
    parsed = urllib.parse.urlparse((base_url or "").strip())
    if parsed.scheme == "https" and bool(parsed.netloc):
        return True
    if parsed.scheme == "http" and parsed.hostname in ("127.0.0.1", "localhost"):
        return True
    return False


def _validate_tspl_payload(raw_bytes: bytes) -> None:
    if not raw_bytes:
        raise ValueError("Bo'sh TSPL buyrug'i")
    if len(raw_bytes) > MAX_TSPL_BYTES:
        raise ValueError("TSPL ma'lumoti ruxsat etilgan hajmdan (4 MB) katta")
    if not raw_bytes.startswith(b"SIZE "):
        raise ValueError("Noto'g'ri TSPL formati (xavfsizlik filtri blokladi)")


def _ps_quote(value: str) -> str:
    """Safely quote any Unicode path/string for PowerShell single-quoted literals."""
    return "'" + str(value or "").replace("'", "''") + "'"


def _encode_ps_utf16le(script: str) -> str:
    """Encode PowerShell script as UTF-16LE Base64 for -EncodedCommand (100% Cyrillic/Unicode safe)."""
    return base64.b64encode(script.encode("utf-16-le")).decode("ascii")


def _build_self_replace_ps_script(pid: int, new_exe: Path, cur_exe: Path) -> str:
    """Build Unicode-safe PowerShell updater script that waits for exit, swaps EXE, and relaunches."""
    src_q = _ps_quote(str(new_exe.resolve()))
    dst_q = _ps_quote(str(cur_exe.resolve()))
    return (
        f"$pidToWait = {int(pid)}\n"
        f"$src = {src_q}\n"
        f"$dst = {dst_q}\n"
        "try { Wait-Process -Id $pidToWait -Timeout 15 -ErrorAction SilentlyContinue } catch {}\n"
        "Start-Sleep -Milliseconds 600\n"
        "for ($i = 0; $i -lt 20; $i++) {\n"
        "  try {\n"
        "    if (Test-Path -LiteralPath $src) {\n"
        "      Move-Item -LiteralPath $src -Destination $dst -Force -ErrorAction Stop\n"
        "      break\n"
        "    }\n"
        "    break\n"
        "  } catch {\n"
        "    Start-Sleep -Milliseconds 700\n"
        "  }\n"
        "}\n"
        "if (Test-Path -LiteralPath $dst) {\n"
        "  Start-Process -FilePath $dst -ArgumentList '--background'\n"
        "}\n"
    )


def update_attempt_blocked(cfg: Dict[str, Any], target_version: str, now: float) -> bool:
    """True when auto-update to target_version already failed too often recently."""
    att = cfg.get("update_attempt")
    if not isinstance(att, dict) or str(att.get("version") or "") != target_version:
        return False
    try:
        count = int(att.get("count") or 0)
        at = float(att.get("at") or 0.0)
    except (TypeError, ValueError):
        return False
    return count >= UPDATE_MAX_ATTEMPTS and (now - at) < UPDATE_RETRY_PAUSE_SEC


def record_update_attempt(cfg: Dict[str, Any], target_version: str, now: float) -> None:
    att = cfg.get("update_attempt")
    count = 0
    if isinstance(att, dict) and str(att.get("version") or "") == target_version:
        try:
            count = int(att.get("count") or 0)
        except (TypeError, ValueError):
            count = 0
    cfg["update_attempt"] = {"version": target_version, "count": count + 1, "at": now}


def clear_update_attempt_if_done(cfg: Dict[str, Any]) -> bool:
    """Drop the attempt marker once this build is at (or past) the attempted version."""
    att = cfg.get("update_attempt")
    if not isinstance(att, dict):
        return False
    if _parse_semver(AGENT_VERSION) >= _parse_semver(str(att.get("version") or "")):
        cfg.pop("update_attempt", None)
        return True
    return False


def download_and_verify_update(
    base_url: str,
    agent_token: str,
    expected_sha256: str,
    dest_path: Path,
    progress_cb: Optional[Any] = None,
) -> None:
    """Download updated EXE strictly over HTTPS and verify SHA-256 integrity before accepting."""
    if not _is_safe_update_url(base_url):
        raise RuntimeError("Avto-yangilanish faqat HTTPS serverdan ruxsat etiladi")
    expected = (expected_sha256 or "").strip().lower()
    if len(expected) != 64:
        raise RuntimeError("Server SHA-256 imzosi yaroqsiz")

    url = base_url.rstrip("/") + "/print/agent/download"
    req = urllib.request.Request(
        url,
        headers={"X-Print-Agent-Token": agent_token},
        method="GET",
    )
    hasher = hashlib.sha256()
    tmp_path = dest_path.with_suffix(".tmp")
    try:
        with urllib.request.urlopen(req, timeout=180.0) as resp, tmp_path.open("wb") as out:
            total = int(resp.headers.get("Content-Length") or 0)
            received = 0
            last_pct = 0
            while True:
                chunk = resp.read(65536)
                if not chunk:
                    break
                hasher.update(chunk)
                out.write(chunk)
                received += len(chunk)
                if progress_cb and total > 0:
                    pct = int((received * 100) // total)
                    if pct >= last_pct + 25:
                        last_pct = (pct // 25) * 25
                        progress_cb(min(100, last_pct))
        actual = hasher.hexdigest().lower()
        if not hmac.compare_digest(actual, expected):
            tmp_path.unlink(missing_ok=True)
            raise RuntimeError("SHA-256 tekshiruvi mos kelmadi — yangilanish bekor qilindi!")
        tmp_path.replace(dest_path)
    except Exception:
        tmp_path.unlink(missing_ok=True)
        raise


def launch_self_replace_and_restart(new_exe: Path) -> None:
    """Spawn a hidden Unicode-safe PowerShell helper to swap the frozen EXE and relaunch --background."""
    cur_exe = Path(sys.executable).resolve()
    ps_script = _build_self_replace_ps_script(os.getpid(), new_exe, cur_exe)
    encoded = _encode_ps_utf16le(ps_script)
    subprocess.Popen(
        [
            "powershell.exe",
            "-NoProfile",
            "-NonInteractive",
            "-WindowStyle",
            "Hidden",
            "-EncodedCommand",
            encoded,
        ],
        # CREATE_NO_WINDOW alone: PowerShell gets a hidden console that any child inherits.
        # (DETACHED_PROCESS would make every console child pop up its own black window.)
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)
        | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0),
        close_fds=True,
    )


def _http_post_json(
    base_url: str,
    path: str,
    payload: Dict[str, Any],
    agent_token: str = "",
    timeout: float = 15.0,
) -> Dict[str, Any]:
    url = base_url.rstrip("/") + path
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    headers = {"Content-Type": "application/json", "Accept": "application/json"}
    if agent_token:
        headers["X-Print-Agent-Token"] = agent_token
    req = urllib.request.Request(url, data=body, headers=headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
            return json.loads(raw) if raw else {}
    except urllib.error.HTTPError as exc:
        err_body = exc.read().decode("utf-8", errors="replace")
        detail = err_body
        try:
            detail = json.loads(err_body).get("detail", err_body)
        except Exception:
            pass
        raise RuntimeError(f"HTTP {exc.code}: {detail}") from exc


# ---------------------------------------------------------------------------
# Tkinter Desktop App
# ---------------------------------------------------------------------------


class PrintAgentApp:
    def __init__(self, root: tk.Tk, start_in_background: bool = False) -> None:
        self.root = root
        self.root.title(f"Hisobchi Print Agent v{AGENT_VERSION} (XP-365B)")
        self.root.geometry("540x490")
        self.root.minsize(480, 430)

        self.cfg = load_config()
        if clear_update_attempt_if_done(self.cfg):
            try:
                save_config(self.cfg)
            except Exception:
                pass
        self.stop_event = threading.Event()
        self.ui_queue: "queue.Queue[Tuple[str, Any]]" = queue.Queue()
        self.tray_icon = None
        self.tray_online_state: Optional[bool] = None
        self.update_in_progress = False
        self.printers: List[str] = list_windows_printers()
        self.cfg["selected_printer"] = pick_xp365b(
            self.printers, str(self.cfg.get("selected_printer") or "")
        )

        self._build_ui()
        self._refresh_ui_state()
        self._log("Dastur ishga tushdi. USB printerlar tekshirildi.")
        if self.printers:
            self._log(f"Topilgan printerlar ({len(self.printers)}): {', '.join(self.printers[:4])}")
        else:
            self._log("⚠️ Printer topilmadi — XP-365B USB kabelini va drayverini tekshiring.")

        if _HAS_TRAY:
            self._start_tray_icon()

        if start_in_background and bool(self.cfg.get("agent_token")):
            self.root.withdraw()

        self.worker = threading.Thread(target=self._poll_loop, daemon=True)
        self.worker.start()
        self.root.after(150, self._drain_ui_queue)
        self.root.protocol("WM_DELETE_WINDOW", self._on_window_close)

    def _build_ui(self) -> None:
        pad = {"padx": 10, "pady": 6}

        # Top status banner
        top = ttk.Frame(self.root)
        top.pack(fill="x", **pad)
        self.status_lbl = ttk.Label(
            top, text="🔴 Serverga ulanmagan", font=("Segoe UI", 11, "bold")
        )
        self.status_lbl.pack(side="left")
        self.station_lbl = ttk.Label(top, text="", font=("Segoe UI", 9))
        self.station_lbl.pack(side="right")

        # Connection / Pairing box (server address stays hidden inside app)
        conn = ttk.LabelFrame(self.root, text="1. Hisobchi serverga ulash")
        conn.pack(fill="x", **pad)

        r2 = ttk.Frame(conn)
        r2.pack(fill="x", padx=8, pady=6)
        ttk.Label(r2, text="6 xonali kod:", width=11).pack(side="left")
        self.code_var = tk.StringVar()
        self.code_entry = ttk.Entry(r2, textvariable=self.code_var, width=16, font=("Segoe UI", 11, "bold"))
        self.code_entry.pack(side="left", padx=(0, 8))
        self.pair_btn = ttk.Button(r2, text="🔗 Ulash", command=self._on_pair_click)
        self.pair_btn.pack(side="left", padx=(0, 6))
        self.unpair_btn = ttk.Button(r2, text="🔌 Uzish", command=self._on_unpair_click)
        self.unpair_btn.pack(side="left")

        # USB Printer box
        pbox = ttk.LabelFrame(self.root, text="2. USB Printer (Xprinter XP-365B)")
        pbox.pack(fill="x", **pad)

        pr = ttk.Frame(pbox)
        pr.pack(fill="x", padx=8, pady=6)
        self.printer_var = tk.StringVar(value=str(self.cfg.get("selected_printer") or ""))
        self.printer_combo = ttk.Combobox(
            pr, textvariable=self.printer_var, values=self.printers, state="readonly"
        )
        self.printer_combo.pack(side="left", fill="x", expand=True, padx=(0, 6))
        self.printer_combo.bind("<<ComboboxSelected>>", self._on_printer_selected)
        ttk.Button(pr, text="🔄 Yangilash", command=self._refresh_printers).pack(side="left", padx=(0, 6))
        ttk.Button(pr, text="🧪 Test 58×40", command=self._on_test_print).pack(side="left")

        opt = ttk.Frame(pbox)
        opt.pack(fill="x", padx=8, pady=(0, 6))
        self.autostart_var = tk.BooleanVar(value=get_autostart_enabled())
        ttk.Checkbutton(
            opt,
            text="Windows bilan avto-start",
            variable=self.autostart_var,
            command=self._on_autostart_toggle,
        ).pack(side="left")
        ttk.Button(
            opt,
            text="⬆️ Yangilash",
            command=self._on_manual_update_check,
        ).pack(side="right", padx=(6, 0))
        ttk.Button(
            opt,
            text="📌 O'rnatish (Desktop + Avto-start)",
            command=self._on_install_click,
        ).pack(side="right")

        # Live Log box
        lbox = ttk.LabelFrame(self.root, text="3. Jonli chop etish jurnali")
        lbox.pack(fill="both", expand=True, **pad)
        self.log_text = tk.Text(lbox, height=12, state="disabled", font=("Consolas", 9), wrap="word")
        scroll = ttk.Scrollbar(lbox, command=self.log_text.yview)
        self.log_text.configure(yscrollcommand=scroll.set)
        self.log_text.pack(side="left", fill="both", expand=True, padx=(6, 0), pady=6)
        scroll.pack(side="right", fill="y", pady=6)

    def _log(self, msg: str) -> None:
        stamp = time.strftime("%H:%M:%S")
        line = f"[{stamp}] {msg}\n"
        self.log_text.configure(state="normal")
        self.log_text.insert("end", line)
        self.log_text.see("end")
        self.log_text.configure(state="disabled")

    def _refresh_ui_state(self) -> None:
        paired = bool(self.cfg.get("agent_token"))
        if paired:
            self.code_entry.configure(state="disabled")
            self.pair_btn.configure(state="disabled")
            self.unpair_btn.configure(state="normal")
            self.station_lbl.configure(text=f"🖥 {self.cfg.get('station_name') or ''}")
        else:
            self.code_entry.configure(state="normal")
            self.pair_btn.configure(state="normal")
            self.unpair_btn.configure(state="disabled")
            self.status_lbl.configure(text="🔴 Serverga ulanmagan (6 xonali kod kiriting)")
            self.station_lbl.configure(text="")

    def _refresh_printers(self) -> None:
        self.printers = list_windows_printers()
        self.printer_combo.configure(values=self.printers)
        cur = self.printer_var.get()
        picked = pick_xp365b(self.printers, cur)
        self.printer_var.set(picked)
        self.cfg["selected_printer"] = picked
        save_config(self.cfg)
        self._log(f"Printerlar yangilandi ({len(self.printers)} ta). Faol: {picked or 'yoq'}")
        if self.cfg.get("agent_token"):
            threading.Thread(target=self._push_selected_printer, args=(picked,), daemon=True).start()

    def _on_printer_selected(self, _event=None) -> None:
        picked = self.printer_var.get().strip()
        self.cfg["selected_printer"] = picked
        save_config(self.cfg)
        self._log(f"USB printer tanlandi: {picked}")
        if self.cfg.get("agent_token"):
            threading.Thread(target=self._push_selected_printer, args=(picked,), daemon=True).start()

    def _push_selected_printer(self, picked: str) -> None:
        try:
            _http_post_json(
                str(self.cfg.get("server_url") or DEFAULT_SERVER_URL),
                "/print/agent/heartbeat",
                {
                    "printers": self.printers,
                    "selected_printer": picked,
                    "force_select": True,
                    "agent_version": AGENT_VERSION,
                },
                agent_token=str(self.cfg.get("agent_token") or ""),
            )
        except Exception as exc:
            self.ui_queue.put(("log", f"⚠️ Printerni serverga yuborishda xato: {_mask_server_url(str(exc), str(self.cfg.get('server_url') or ''))}"))

    def _on_autostart_toggle(self) -> None:
        try:
            enabled = bool(self.autostart_var.get())
            set_autostart_enabled(enabled)
            self._log(
                "✅ Windows avto-start YOQILDI." if enabled else "ℹ️ Windows avto-start O'CHIRILDI."
            )
        except Exception as exc:
            self._log(f"⚠️ Avto-start xatosi: {exc}")

    def _on_install_click(self) -> None:
        try:
            path, sc_ok = install_to_windows_user_profile()
            self.autostart_var.set(True)
            self._log(f"✅ O'rnatildi: {path}" + (" (+ Desktop yorliq)" if sc_ok else ""))
            messagebox.showinfo(
                "O'rnatildi",
                "✅ Hisobchi Print Agent kompyuterga o'rnatildi!\n\n"
                "• Ish stolida (Desktop) yorliq yaratildi\n"
                "• Windows yoqilganda avtomatik ishga tushadi\n"
                "• Hech qanday qo'shimcha kutubxona kerak emas!",
            )
        except Exception as exc:
            self._log(f"❌ O'rnatish xatosi: {exc}")
            messagebox.showerror("O'rnatish xatosi", str(exc))

    def _on_test_print(self) -> None:
        printer = self.printer_var.get().strip()
        if not printer:
            messagebox.showwarning("Printer yo'q", "Avval USB printerni tanlang!")
            return
        try:
            send_raw_bytes_to_printer(printer, build_local_test_tspl(), doc_name="Hisobchi Test 58x40")
            self._log(f"🧪 Test 58×40 etiketka «{printer}» ga yuborildi ✅")
        except Exception as exc:
            self._log(f"❌ Test chop etish xatosi: {exc}")
            messagebox.showerror("Chop etish xatosi", str(exc))

    def _on_pair_click(self) -> None:
        code = self.code_var.get().strip()
        url = str(self.cfg.get("server_url") or DEFAULT_SERVER_URL).strip().rstrip("/")
        if not code or len(code) < 4:
            messagebox.showwarning("Kod kerak", "Hisobchi ilovasidan olingan 6 xonali kodni kiriting!")
            return

        self.pair_btn.configure(state="disabled")
        self._log("Serverga ulanilmoqda...")

        def _do_pair():
            try:
                printers = list_windows_printers()
                selected = pick_xp365b(printers, self.printer_var.get().strip())
                res = _http_post_json(
                    url,
                    "/print/agent/pair",
                    {
                        "code": code,
                        "pc_name": socket.gethostname(),
                        "printers": printers,
                        "selected_printer": selected,
                        "os_info": f"{platform.system()} {platform.release()}",
                        "agent_version": AGENT_VERSION,
                    },
                )
                self.ui_queue.put(("paired", (url, printers, res)))
            except Exception as exc:
                self.ui_queue.put(("pair_error", _mask_server_url(str(exc), url)))

        threading.Thread(target=_do_pair, daemon=True).start()

    def _on_unpair_click(self) -> None:
        if not messagebox.askyesno("Uzish", "Bu kompyuterni serverdan uzishni tasdiqlaysizmi?"):
            return
        self.cfg["agent_token"] = ""
        self.cfg["station_id"] = None
        save_config(self.cfg)
        self.code_var.set("")
        self._refresh_ui_state()
        self._log("🔌 Serverdan uzildi. Yangi 6 xonali kod bilan qayta ulashingiz mumkin.")

    def _on_manual_update_check(self) -> None:
        if not self.cfg.get("agent_token"):
            messagebox.showinfo("Ulash kerak", "Avval kompyuterni 6 xonali kod bilan serverga ulang.")
            return
        self._log("🔎 Serverda yangi versiya tekshirilmoqda...")
        threading.Thread(target=self._check_for_update, args=(True,), daemon=True).start()

    def _check_for_update(self, manual: bool = False) -> None:
        if self.update_in_progress:
            return
        token = str(self.cfg.get("agent_token") or "").strip()
        base_url = str(self.cfg.get("server_url") or DEFAULT_SERVER_URL).strip()
        if not token or not _is_safe_update_url(base_url):
            return
        try:
            meta = _http_get_json(base_url, "/print/agent/version", agent_token=token, timeout=12.0)
            if not meta.get("available"):
                if manual:
                    self.ui_queue.put(("log", f"ℹ️ Hozirgi versiya eng yangi (v{AGENT_VERSION})."))
                return
            srv_ver = str(meta.get("version") or "").strip()
            srv_sha = str(meta.get("sha256") or "").strip().lower()
            if _parse_semver(srv_ver) <= _parse_semver(AGENT_VERSION):
                if manual:
                    self.ui_queue.put(("log", f"✅ Eng oxirgi versiya o'rnatilgan (v{AGENT_VERSION})."))
                return

            if not getattr(sys, "frozen", False):
                self.ui_queue.put(("log", f"⬆️ Yangi versiya mavjud: v{srv_ver} (skript rejimida avto-o'rnatilmaydi)"))
                return

            if not manual and update_attempt_blocked(self.cfg, srv_ver, time.time()):
                # Swap already failed repeatedly: don't re-download every 30 min.
                return

            self.update_in_progress = True
            self.ui_queue.put(("log", f"⬆️ Yangi versiya topildi: v{AGENT_VERSION} → v{srv_ver}. Yuklanmoqda..."))
            cur_exe = Path(sys.executable).resolve()
            new_exe = cur_exe.with_name("HisobchiPrintAgent.new.exe")
            download_and_verify_update(
                base_url,
                token,
                srv_sha,
                new_exe,
                progress_cb=lambda p: self.ui_queue.put(("log", f"⬇️ Yangilanish yuklanmoqda: {p}%")),
            )
            self.ui_queue.put(("log", f"🔐 SHA-256 tasdiqlandi! v{srv_ver} ga qayta ishga tushirilmoqda..."))
            record_update_attempt(self.cfg, srv_ver, time.time())
            try:
                save_config(self.cfg)
            except Exception:
                pass
            launch_self_replace_and_restart(new_exe)
            self.ui_queue.put(("quit_app", None))
        except Exception as exc:
            self.update_in_progress = False
            if manual:
                self.ui_queue.put(("log", f"⚠️ Yangilash tekshiruvida xato: {_mask_server_url(str(exc), base_url)}"))

    def _poll_loop(self) -> None:
        last_hb = 0.0
        last_upd = time.monotonic() - UPDATE_CHECK_INTERVAL_SEC + 15.0  # first check 15s after start
        was_online = False
        while not self.stop_event.is_set():
            token = str(self.cfg.get("agent_token") or "").strip()
            base_url = str(self.cfg.get("server_url") or DEFAULT_SERVER_URL).strip()
            if not token:
                time.sleep(0.8)
                continue

            now = time.monotonic()
            if now - last_upd >= UPDATE_CHECK_INTERVAL_SEC:
                last_upd = now
                if not self.update_in_progress:
                    threading.Thread(
                        target=self._check_for_update, args=(False,), daemon=True
                    ).start()
            try:
                # Periodic heartbeat (updates online badge & printer list)
                if now - last_hb >= HEARTBEAT_INTERVAL_SEC:
                    printers = list_windows_printers()
                    hb = _http_post_json(
                        base_url,
                        "/print/agent/heartbeat",
                        {
                            "printers": printers,
                            "selected_printer": str(self.cfg.get("selected_printer") or ""),
                            "force_select": False,
                            "os_info": f"{platform.system()} {platform.release()}",
                            "agent_version": AGENT_VERSION,
                        },
                        agent_token=token,
                        timeout=10.0,
                    )
                    last_hb = now
                    srv_printer = str(hb.get("selected_printer") or "").strip()
                    srv_name = str(hb.get("station_name") or "").strip()
                    self.ui_queue.put(("hb_ok", (printers, srv_printer, srv_name)))
                    if not was_online:
                        was_online = True
                        self.ui_queue.put(("log", f"🟢 Server bilan aloqa faol ({srv_name})"))

                # Claim next pending print job
                claimed = _http_post_json(
                    base_url,
                    "/print/agent/claim",
                    {},
                    agent_token=token,
                    timeout=15.0,
                )
                job = claimed.get("job")
                if job and isinstance(job, dict):
                    job_id = int(job["id"])
                    target_printer = str(
                        job.get("printer_name") or self.cfg.get("selected_printer") or ""
                    ).strip()
                    total_labels = int(job.get("total_labels") or 1)
                    tpl = str(job.get("template_slug") or "58x40")
                    tspl_b64 = str(job.get("tspl_base64") or "")
                    self.ui_queue.put(
                        ("log", f"📥 Buyruq #{job_id}: {total_labels} ta ({tpl}) → {target_printer}")
                    )
                    try:
                        tspl_bytes = base64.b64decode(tspl_b64)
                        _validate_tspl_payload(tspl_bytes)
                        send_raw_bytes_to_printer(
                            target_printer,
                            tspl_bytes,
                            doc_name=f"Hisobchi Job #{job_id}",
                        )
                        _http_post_json(
                            base_url,
                            "/print/agent/complete",
                            {"job_id": job_id, "ok": True},
                            agent_token=token,
                            timeout=10.0,
                        )
                        self.ui_queue.put(
                            ("log", f"✅ Buyruq #{job_id} muvaffaqiyatli chop etildi ({total_labels} ta)!")
                        )
                    except Exception as p_exc:
                        err_msg = str(p_exc)
                        self.ui_queue.put(("log", f"❌ Buyruq #{job_id} xatosi: {err_msg}"))
                        try:
                            _http_post_json(
                                base_url,
                                "/print/agent/complete",
                                {"job_id": job_id, "ok": False, "error_message": err_msg[:450]},
                                agent_token=token,
                                timeout=10.0,
                            )
                        except Exception:
                            pass
                    continue  # immediately check if another job is queued
            except Exception as exc:
                err_s = _mask_server_url(str(exc), base_url)
                if "HTTP 401" in err_s:
                    self.ui_queue.put(("token_revoked", err_s))
                    was_online = False
                else:
                    if was_online:
                        was_online = False
                        self.ui_queue.put(("offline", err_s))
                time.sleep(3.0)
                continue

            time.sleep(POLL_INTERVAL_SEC)

    def _drain_ui_queue(self) -> None:
        while True:
            try:
                kind, data = self.ui_queue.get_nowait()
            except queue.Empty:
                break

            if kind == "log":
                self._log(str(data))
            elif kind == "paired":
                url, printers, res = data
                self.cfg["server_url"] = url
                self.cfg["agent_token"] = str(res.get("agent_token") or "")
                self.cfg["station_id"] = res.get("station_id")
                self.cfg["station_name"] = str(res.get("station_name") or socket.gethostname())
                self.cfg["selected_printer"] = str(res.get("selected_printer") or "")
                save_config(self.cfg)
                self.printers = printers
                self.printer_combo.configure(values=printers)
                if self.cfg["selected_printer"]:
                    self.printer_var.set(self.cfg["selected_printer"])
                self._refresh_ui_state()
                self.status_lbl.configure(text="🟢 Serverga ulangan — chop etishga tayyor!")
                self._set_tray_online(True)
                self._log(f"✅ Ulandi! Kompyuter: {self.cfg['station_name']} • Printer: {self.cfg['selected_printer']}")
            elif kind == "pair_error":
                self.pair_btn.configure(state="normal")
                self._log(f"❌ Ulashda xato: {data}")
                messagebox.showerror("Ulash xatosi", str(data))
            elif kind == "hb_ok":
                printers, srv_printer, srv_name = data
                if printers:
                    self.printers = printers
                    self.printer_combo.configure(values=printers)
                if srv_printer and srv_printer != self.printer_var.get():
                    self.printer_var.set(srv_printer)
                    self.cfg["selected_printer"] = srv_printer
                    save_config(self.cfg)
                    self._log(f"📱 Telefondan USB printer o'zgartirildi: {srv_printer}")
                if srv_name:
                    self.cfg["station_name"] = srv_name
                    self.station_lbl.configure(text=f"🖥 {srv_name}")
                self.status_lbl.configure(text="🟢 Serverga ulangan — chop etishga tayyor!")
                self._set_tray_online(True)
            elif kind == "offline":
                self.status_lbl.configure(text="🟡 Aloqa uzildi — qayta ulanilmoqda...")
                self._set_tray_online(False)
                self._log(f"⚠️ Aloqa uzildi: {data}")
            elif kind == "token_revoked":
                self.cfg["agent_token"] = ""
                save_config(self.cfg)
                self._refresh_ui_state()
                self._set_tray_online(False)
                self._log("🔴 Bu kompyuter serverdan o'chirilgan. Yangi kod bilan qayta ulang.")
            elif kind == "show_window":
                self.root.deiconify()
                self.root.lift()
                self.root.focus_force()
            elif kind == "quit_app":
                self._quit_completely()
                return

        if not self.stop_event.is_set():
            self.root.after(150, self._drain_ui_queue)

    def _start_tray_icon(self) -> None:
        if not _HAS_TRAY:
            return
        menu = pystray.Menu(
            pystray.MenuItem("Oynani ochish", lambda _ic, _it: self.ui_queue.put(("show_window", None)), default=True),
            pystray.MenuItem("🧪 Test 58×40", lambda _ic, _it: self.root.after(0, self._on_test_print)),
            pystray.MenuItem("⬆️ Yangilashni tekshirish", lambda _ic, _it: self.root.after(0, self._on_manual_update_check)),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("❌ Chiqish (to'xtatish)", lambda _ic, _it: self.ui_queue.put(("quit_app", None))),
        )
        self.tray_icon = pystray.Icon(
            "HisobchiPrintAgent",
            _make_tray_icon_image(False),
            "Hisobchi Print Agent (XP-365B)",
            menu,
        )
        threading.Thread(target=self.tray_icon.run, daemon=True).start()

    def _set_tray_online(self, online: bool) -> None:
        if not _HAS_TRAY or self.tray_icon is None or self.tray_online_state == online:
            return
        self.tray_online_state = online
        try:
            self.tray_icon.icon = _make_tray_icon_image(online)
            self.tray_icon.title = (
                "Hisobchi Print Agent — ONLAYN"
                if online
                else "Hisobchi Print Agent — OFLAYN"
            )
        except Exception:
            pass

    def _on_window_close(self) -> None:
        """Hide to Windows System Tray instead of killing the agent when X is clicked."""
        if _HAS_TRAY and self.tray_icon is not None:
            self.root.withdraw()
            self._log("ℹ️ Oyna yashirildi — dastur soat yonida (tray) jim ishlab turibdi.")
        else:
            self._quit_completely()

    def _quit_completely(self) -> None:
        self.stop_event.set()
        if self.tray_icon is not None:
            try:
                self.tray_icon.stop()
            except Exception:
                pass
        try:
            self.root.destroy()
        except Exception:
            pass


def main() -> None:
    mutex = _acquire_single_instance_mutex()
    if mutex is False:
        # Already running in tray/background
        return
    start_bg = "--background" in sys.argv
    root = tk.Tk()
    try:
        ttk.Style().theme_use("vista")
    except Exception:
        pass
    PrintAgentApp(root, start_in_background=start_bg)
    root.mainloop()
    # Hard exit: a lingering tray/worker thread must not keep the EXE locked, otherwise the
    # updater cannot replace it and the relaunched copy exits on the single-instance mutex.
    os._exit(0)


if __name__ == "__main__":
    main()
