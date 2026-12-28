#!/usr/bin/env python3
"""One-click PS5 ElNino jailbreak installer (Windows/Linux).

The installer manages a Docker Compose stack:
  * ps5-elnino   - DNS + HTTPS ElNino + external payload watcher (single image)
  * ps5upload    - PS5Upload engine/web UI

It does not modify PS5 firmware. PS5 DNS and the first ElNino launch are
one-time manual steps described in the GUI and the included guide.
"""
from __future__ import annotations

import ipaddress
import getpass
import json
import shlex

try:
    import grp
except ImportError:  # Windows
    grp = None  # type: ignore[assignment]
import os
import platform
import queue
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
import webbrowser
import xml.etree.ElementTree as ET
from html import unescape
from pathlib import Path
from urllib.parse import quote

import tkinter as tk
from tkinter import filedialog, messagebox, scrolledtext, simpledialog, ttk

from instance_store import InstanceStore, can_save_password, config_dir, delete_password, load_install_mode, load_password, save_install_mode, save_password

try:
    from tkinterweb import HtmlFrame
except Exception:  # noqa: BLE001
    HtmlFrame = None  # type: ignore[assignment,misc]
from remote_backend import RemoteBackend, RemoteConfig, load_remote_config, save_remote_config

APP_TITLE = "PS5 Jailbreak — установщик"
PROJECT_FILE = "docker-compose.user.yml"
AUTOLOADER_REL = "web/site/payloads/eymenhuda-elninoautoloader.elf"
GUIDE_RELS = [
    "docs/PS5-ElNino-Jailbreak-Guide.pdf",
    "docs/PS5-ElNino-Jailbreak-Guide.html",
    "PS5-ElNino-Jailbreak-Guide.pdf",
    "PS5-ElNino-Jailbreak-Guide.html",
    "ps5-guide/PS5-ElNino-Jailbreak-Guide.pdf",
    "ps5-guide/PS5-ElNino-Jailbreak-Guide.html",
]
DEFAULT_TAG = "14.0.11"
COMPONENTS_FILE = "components.json"
PATCH_STATE_FILE = "local_patches.json"
ELNINO_PAGE_COMMIT = "8f31ebd"
ELNINO_PAGE_COMMIT_FULL = "8f31ebde107afa98dbda9a8f5ab47c6e0e87f42e"
PR54_FILES = [
    "src/core.js",
    "src/native/boot.fast.js",
    "src/webkit/fontranges-entry.js",
]
COMPONENT_DEFS = [
    {
        "key": "autoloader",
        "name": "ElNino Autoloader",
        "repo": "Ace-Fan/elnino-autoloader",
        "asset": "eymenhuda-elninoautoloader.elf",
        "target": "web/site/payloads/eymenhuda-elninoautoloader.elf",
        "default": "elnino-v1.0.8",
        "note": "Ace-Fan fork 1.0.8: встроенный PM NG 0.7.8 с патчем 14.40/14.42. После обновления удалите старую иконку, нажмите «Установить ElNino на PS5» и перезагрузите PS5.",
    },
    {
        "key": "payloadmanager",
        "name": "Payload Manager NG",
        "repo": "corgan2222/ps5-payload-manager",
        "asset": "pldmgr-ng_v0.7.8.elf",
        "target": "web/site/payloads/pldmgr.elf",
        "default": "v0.7.8",
        "local_only": True,
        "note": "PM NG 0.7.8 с патчем 14.40/14.42. Загружается при следующем запуске цепочки ElNino; использует ту же папку /data/pldmgr и порт 8084. Автообновление с upstream отключено: обычный 0.7.8 не запускается на 14.40/14.42.",
    },
    {
        "key": "kstuff",
        "name": "kstuff-ng-14.xx",
        "repo": "Fenix46/kstuff-ng-14.xx",
        "asset": "kstuff.elf",
        "target": "web/site/payloads/kstuff.elf",
        "default": "v0.1.6",
        "note": "Применится при следующем запуске цепочки ElNino.",
    },
    {
        "key": "shadowmountplus",
        "name": "ShadowMountPlus",
        "repo": "drakmor/ShadowMountPlus",
        "asset": "shadowmountplus.elf",
        "target": "web/site/payloads/shadowmountplus.elf",
        "default": "1.17beta13b",
        "note": "Применится при следующем запуске цепочки ElNino.",
    },
    {
        "key": "ps5upload",
        "name": "PS5Upload",
        "repo": "phantomptr/ps5upload",
        "asset_template": "ps5upload-{ver}.elf",
        "target": "web/site/payloads/ps5upload.elf",
        "default": "v14.0.11",
        "env_tag": True,
        "note": "Движок и helper обновляются вместе; контейнер PS5Upload кратковременно перезапустится.",
    },
]


def frozen() -> bool:
    return bool(getattr(sys, "frozen", False))


def project_root() -> Path:
    """Find the directory containing docker-compose.user.yml."""
    here = Path(sys.executable if frozen() else __file__).resolve()
    candidates = [here.parent]
    if not frozen():
        candidates.insert(0, here.parent.parent)
    candidates.append(Path.cwd())
    for base in candidates:
        for candidate in (base, base / "app"):
            if (candidate / PROJECT_FILE).is_file():
                return candidate.resolve()
    return candidates[0]


def run_no_window(args, **kwargs):
    if os.name == "nt":
        kwargs.setdefault("creationflags", subprocess.CREATE_NO_WINDOW)
    return subprocess.run(args, **kwargs)


def run_capture(args, timeout=15, env=None):
    try:
        kwargs = {
            "capture_output": True,
            "text": True,
            "encoding": "utf-8",
            "errors": "replace",
            "timeout": timeout,
        }
        if env is not None:
            kwargs["env"] = env
        if os.name == "nt":
            kwargs["creationflags"] = subprocess.CREATE_NO_WINDOW
        p = subprocess.run(args, **kwargs)
        return p.returncode, (p.stdout or "") + (p.stderr or "")
    except FileNotFoundError:
        return 127, "not found"
    except subprocess.TimeoutExpired:
        return 124, "timeout"
    except Exception as exc:  # noqa: BLE001
        return 1, str(exc)


def docker_exe() -> str | None:
    found = shutil.which("docker")
    if found:
        return found
    if os.name == "nt":
        for p in (
            r"C:\Program Files\Docker\Docker\resources\bin\docker.exe",
            r"C:\ProgramData\DockerDesktop\version-bin\docker.exe",
        ):
            if Path(p).exists():
                return p
    return None


def docker_ready() -> tuple[bool, str]:
    exe = docker_exe()
    if not exe:
        return False, "Docker не найден в PATH"
    rc, out = run_capture([exe, "info", "--format", "{{.ServerVersion}}"], timeout=12)
    if rc != 0:
        if os.name == "nt":
            return False, "Docker установлен, но daemon не запущен (откройте Docker Desktop)"
        return False, "Docker установлен, но daemon недоступен. Проверьте: sudo systemctl status docker; после установки перезайдите в сеанс (группа docker)."
    lines = [line.strip() for line in out.splitlines() if line.strip()]
    return True, f"Docker {lines[-1] if lines else 'работает'}"


def compose_prefix() -> tuple[list[str] | None, str]:
    exe = docker_exe()
    if not exe:
        return None, "Docker не найден"
    rc, _ = run_capture([exe, "compose", "version"], timeout=10)
    if rc == 0:
        return [exe, "compose"], "docker compose"
    dc = shutil.which("docker-compose")
    if dc:
        rc2, _ = run_capture([dc, "version"], timeout=10)
        if rc2 == 0:
            return [dc], "docker-compose"
    return None, "Docker Compose не найден"


def local_ipv4() -> str:
    for target in ("8.8.8.8", "1.1.1.1"):
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            s.connect((target, 80))
            value = s.getsockname()[0]
            if value and not value.startswith("127."):
                return value
        except OSError:
            pass
        finally:
            s.close()
    try:
        return socket.gethostbyname(socket.gethostname())
    except OSError:
        return "192.168.1.50"


def read_env(path: Path) -> dict[str, str]:
    data: dict[str, str] = {}
    if not path.is_file():
        return data
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        data[key.strip()] = value.strip().strip('"').strip("'")
    return data


def valid_ipv4(value: str) -> bool:
    try:
        ipaddress.IPv4Address(value)
        return True
    except ValueError:
        return False


def open_path(path: Path) -> None:
    if not path.exists():
        raise FileNotFoundError(path)
    if os.name == "nt":
        os.startfile(str(path))  # type: ignore[attr-defined]
    elif sys.platform == "darwin":
        subprocess.Popen(["open", str(path)])
    else:
        subprocess.Popen(["xdg-open", str(path)])


def load_component_versions(root: Path) -> dict[str, str]:
    data = {c["key"]: c["default"] for c in COMPONENT_DEFS}
    raw: dict = {}
    p = root / COMPONENTS_FILE
    if p.is_file():
        try:
            raw = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            raw = {}
    for c in COMPONENT_DEFS:
        if raw.get(c["key"]):
            data[c["key"]] = str(raw[c["key"]])
    # Existing installations may have PS5Upload pinned in .env only.
    env = read_env(root / ".env")
    tag = env.get("PS5UPLOAD_TAG")
    if tag and not raw.get("ps5upload"):
        data["ps5upload"] = tag if tag.startswith("v") else "v" + tag
    return data


def save_component_versions(root: Path, data: dict[str, str]) -> None:
    (root / COMPONENTS_FILE).write_text(
        json.dumps({c["key"]: data.get(c["key"], c["default"]) for c in COMPONENT_DEFS}, indent=2) + "\n",
        encoding="utf-8",
    )


def update_env_value(path: Path, key: str, value: str) -> bool:
    if not path.is_file():
        return False
    lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    found = False
    out = []
    for line in lines:
        if line.strip().startswith(key + "="):
            out.append(f"{key}={value}")
            found = True
        else:
            out.append(line)
    if not found:
        out.append(f"{key}={value}")
    path.write_text("\n".join(out) + "\n", encoding="utf-8")
    return True


RELEASES_CACHE_FILE = "releases-cache.json"


def _release_cache_path() -> Path:
    return config_dir() / RELEASES_CACHE_FILE


def _load_release_cache() -> dict:
    path = _release_cache_path()
    try:
        if path.is_file():
            data = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return data
    except (OSError, ValueError):
        pass
    return {}


def _save_release_cache(data: dict) -> None:
    try:
        path = _release_cache_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(data, ensure_ascii=False) + "\n", encoding="utf-8")
    except OSError:
        pass


def _github_headers(accept: str = "application/vnd.github+json") -> dict:
    headers = {"User-Agent": "PS5-Jailbreak-Installer", "Accept": accept}
    token = os.environ.get("GITHUB_TOKEN", "").strip()
    if token:
        headers["Authorization"] = f"Bearer {token}"
    return headers


def _asset_name(comp: dict, tag: str) -> str | None:
    ver = tag[1:] if tag.startswith("v") else tag
    if comp.get("asset"):
        return str(comp["asset"])
    if comp.get("asset_template"):
        return str(comp["asset_template"]).format(ver=ver)
    return None


def _fetch_releases_api(comp: dict) -> list[dict]:
    url = f"https://api.github.com/repos/{comp['repo']}/releases?per_page=30"
    req = urllib.request.Request(url, headers=_github_headers())
    with urllib.request.urlopen(req, timeout=20) as resp:
        releases = json.loads(resp.read().decode("utf-8"))
    out: list[dict] = []
    for rel in releases:
        tag = str(rel.get("tag_name") or "")
        if not tag or rel.get("draft"):
            continue
        asset = None
        for item in rel.get("assets", []):
            name = item.get("name")
            if name == _asset_name(comp, tag):
                asset = item
                break
        if not asset:
            continue
        out.append(
            {
                "tag": tag,
                "asset_name": asset.get("name"),
                "asset_url": asset.get("browser_download_url"),
                "size": asset.get("size"),
                "name": rel.get("name") or tag,
                "body": rel.get("body") or "",
                "html_url": rel.get("html_url") or "",
                "published_at": rel.get("published_at") or "",
            }
        )
    return out


def _strip_html(value: str) -> str:
    return re.sub(r"\s+", " ", unescape(re.sub(r"<[^>]+>", " ", value or ""))).strip()


def _fetch_releases_atom(comp: dict) -> list[dict]:
    """Fallback without GitHub API: releases Atom feed plus predictable asset URLs."""
    url = f"https://github.com/{comp['repo']}/releases.atom"
    req = urllib.request.Request(url, headers=_github_headers("application/atom+xml"))
    with urllib.request.urlopen(req, timeout=20) as resp:
        root = ET.fromstring(resp.read())
    ns = "{http://www.w3.org/2005/Atom}"
    out: list[dict] = []
    for entry in root.findall(ns + "entry"):
        href = ""
        for link in entry.findall(ns + "link"):
            if link.get("rel") in (None, "alternate"):
                href = link.get("href") or href
                break
        tag = href.rstrip("/").rsplit("/", 1)[-1] if href else ""
        if not tag:
            tag = (entry.findtext(ns + "title") or "").strip()
        if not tag:
            continue
        tag = unescape(tag)
        asset_name = _asset_name(comp, tag)
        if not asset_name:
            continue
        body = entry.findtext(ns + "content") or entry.findtext(ns + "summary") or ""
        out.append(
            {
                "tag": tag,
                "asset_name": asset_name,
                "asset_url": (
                    f"https://github.com/{comp['repo']}/releases/download/"
                    f"{quote(tag, safe='')}/{quote(asset_name, safe='')}"
                ),
                "size": None,
                "name": tag,
                "body": _strip_html(body),
                "html_url": href or f"https://github.com/{comp['repo']}/releases",
                "published_at": entry.findtext(ns + "published") or entry.findtext(ns + "updated") or "",
            }
        )
    return out


def fetch_component_releases(comp: dict) -> list[dict]:
    cache = _load_release_cache()
    api_error: Exception | None = None
    rels: list[dict] = []
    try:
        rels = _fetch_releases_api(comp)
    except Exception as exc:  # noqa: BLE001
        api_error = exc
        try:
            rels = _fetch_releases_atom(comp)
        except Exception:
            cached = cache.get(comp["key"])
            if isinstance(cached, list) and cached:
                return cached
            raise api_error
    if rels:
        cache[comp["key"]] = rels
        _save_release_cache(cache)
        return rels
    cached = cache.get(comp["key"])
    if isinstance(cached, list) and cached:
        return cached
    return rels


def download_component(url: str, target: Path, timeout: int = 180) -> int:
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_name(target.name + ".download")
    req = urllib.request.Request(url, headers={"User-Agent": "PS5-Jailbreak-Installer"})
    total = 0
    with urllib.request.urlopen(req, timeout=timeout) as resp, open(tmp, "wb") as fh:
        while True:
            chunk = resp.read(1024 * 256)
            if not chunk:
                break
            fh.write(chunk)
            total += len(chunk)
    os.replace(tmp, target)
    return total


def load_local_patches(root: Path) -> dict[str, bool]:
    data = {"pr54": True}
    p = root / PATCH_STATE_FILE
    if p.is_file():
        try:
            raw = json.loads(p.read_text(encoding="utf-8"))
            data["pr54"] = bool(raw.get("pr54", True))
        except (OSError, ValueError):
            pass
    return data


def save_local_patches(root: Path, data: dict[str, bool]) -> None:
    (root / PATCH_STATE_FILE).write_text(
        json.dumps({"pr54": bool(data.get("pr54", True))}, indent=2) + "\n",
        encoding="utf-8",
    )


def apply_pr54(root: Path, enabled: bool) -> None:
    base = root / "patches" / "pr54" / ("patched" if enabled else "upstream")
    if not base.is_dir():
        raise FileNotFoundError(f"Каталог патча не найден: {base}")
    for rel in PR54_FILES:
        src = base / Path(rel)
        dst = root / "web" / "site" / Path(rel)
        if not src.is_file():
            raise FileNotFoundError(f"Файл патча не найден: {src}")
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(src, dst)
    state = load_local_patches(root)
    state["pr54"] = bool(enabled)
    save_local_patches(root, state)


def build_env_text(project: Path, server: str, ps5: str) -> str:
    network = ipaddress.ip_network(f"{server}/24", strict=False)
    allow = f"{network},10.0.0.0/8,172.16.0.0/12,192.168.0.0/16"
    tag = load_component_versions(project).get("ps5upload", "v" + DEFAULT_TAG)
    tag = tag[1:] if tag.startswith("v") else tag
    lines = [
        f"SERVER_IP={server}",
        f"PS5_IP={ps5}",
        f"PS5UPLOAD_TAG={tag}",
        f"PS5UPLOAD_ALLOW_IP={allow}",
        "PS5_DOWNLOADS_DIR=./downloads",
    ]
    return "\n".join(lines) + "\n"


def set_env_tag_text(text: str, tag: str) -> str:
    tag = tag[1:] if tag.startswith("v") else tag
    lines = text.splitlines()
    out = []
    found = False
    for line in lines:
        if line.strip().startswith("PS5UPLOAD_TAG="):
            out.append(f"PS5UPLOAD_TAG={tag}")
            found = True
        else:
            out.append(line)
    if not found:
        out.append(f"PS5UPLOAD_TAG={tag}")
    return "\n".join(out) + "\n"


def native_service_name() -> str:
    if os.name == "nt":
        return "Служба Windows"
    if sys.platform.startswith("linux"):
        return "Служба Linux"
    return "Служба ОС"


def center_window(window: tk.Misc, width: int, height: int) -> None:
    window.update_idletasks()
    screen_w = window.winfo_screenwidth()
    screen_h = window.winfo_screenheight()
    x = max(0, (screen_w - width) // 2)
    y = max(0, (screen_h - height) // 2)
    window.geometry(f"{width}x{height}+{x}+{y}")


def desktop_dir() -> Path:
    if os.name == "nt":
        try:
            import ctypes

            buf = ctypes.create_unicode_buffer(260)
            ctypes.windll.shell32.SHGetFolderPathW(None, 0x10, None, 0, buf)
            if buf.value:
                return Path(buf.value)
        except Exception:  # noqa: BLE001
            pass
    if sys.platform.startswith("linux"):
        configured = os.environ.get("XDG_DESKTOP_DIR")
        if configured:
            return Path(configured).expanduser()
        try:
            out = subprocess.check_output(["xdg-user-dir", "DESKTOP"], text=True, timeout=5).strip()
            if out:
                return Path(out)
        except Exception:  # noqa: BLE001
            pass
    return Path.home() / "Desktop"


def _ps_single_quote(value: str) -> str:
    return value.replace("'", "''")


def create_update_shortcut() -> Path | None:
    """Create/refresh the desktop shortcut that opens Components."""
    if os.name == "nt":
        return _create_windows_shortcut()
    if sys.platform.startswith("linux"):
        return _create_linux_shortcut()
    return None


def _create_windows_shortcut() -> Path | None:
    if getattr(sys, "frozen", False):
        target = Path(sys.executable).resolve()
        arguments = "--updates"
        workdir = target.parent
        icon = target
    else:
        script = Path(__file__).resolve()
        target = Path(sys.executable).resolve()
        arguments = f'"{script}" --updates'
        workdir = script.parent.parent
        icon = script.parent / "icon.ico"
        if not icon.is_file():
            icon = target
    shortcut = desktop_dir() / "PS5 Jailbreak Обновления.lnk"
    lnk_q = _ps_single_quote(str(shortcut))
    target_q = _ps_single_quote(str(target))
    args_q = _ps_single_quote(arguments)
    workdir_q = _ps_single_quote(str(workdir))
    icon_q = _ps_single_quote(str(icon))
    desc_q = _ps_single_quote("PS5 Jailbreak: управление обновлениями")
    script_text = (
        "$WshShell = New-Object -ComObject WScript.Shell\n"
        f"$s = $WshShell.CreateShortcut('{lnk_q}')\n"
        f"$s.TargetPath = '{target_q}'\n"
        f"$s.Arguments = '{args_q}'\n"
        f"$s.WorkingDirectory = '{workdir_q}'\n"
        f"$s.IconLocation = '{icon_q},0'\n"
        f"$s.Description = '{desc_q}'\n"
        "$s.Save()\n"
    )
    tmp = tempfile.NamedTemporaryFile("w", suffix=".ps1", delete=False, encoding="utf-8-sig")
    try:
        tmp.write(script_text)
        tmp.close()
        result = subprocess.run(
            ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", tmp.name],
            capture_output=True,
            text=True,
            timeout=25,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        if result.returncode != 0:
            raise RuntimeError((result.stderr or result.stdout or "PowerShell error").strip())
        return shortcut
    finally:
        try:
            os.unlink(tmp.name)
        except OSError:
            pass


def _desktop_exec_quote(value: str) -> str:
    return '"' + value.replace("\\", "\\\\").replace('"', '\\"').replace("$", "\\$").replace("`", "\\`") + '"'


def _create_linux_shortcut() -> Path | None:
    root = Path(__file__).resolve().parent.parent
    script = root / "PS5JailbreakSetup.sh"
    if not script.is_file():
        return None
    try:
        script.chmod(script.stat().st_mode | 0o111)
    except OSError:
        pass
    desktop = desktop_dir()
    try:
        desktop.mkdir(parents=True, exist_ok=True)
    except OSError:
        return None
    shortcut = desktop / "PS5 Jailbreak Обновления.desktop"
    icon = root / "installer" / "icon.png"
    if not icon.is_file():
        icon = root / "web" / "site" / "project-logo.png"
    lines = [
        "[Desktop Entry]",
        "Type=Application",
        "Version=1.0",
        "Name=PS5 Jailbreak Обновления",
        "Comment=PS5 Jailbreak: управление обновлениями",
        f"Exec=bash {_desktop_exec_quote(str(script))} --updates",
        f"Path={root}",
        f"Icon={icon}" if icon.is_file() else "Icon=utilities-terminal",
        "Terminal=false",
        "Categories=Utility;",
        "StartupNotify=false",
        "",
    ]
    shortcut.write_text("\n".join(lines), encoding="utf-8")
    shortcut.chmod(0o755)
    if shutil.which("gio"):
        try:
            subprocess.run(
                ["gio", "set", str(shortcut), "metadata::trusted", "true"],
                capture_output=True,
                timeout=10,
            )
        except Exception:  # noqa: BLE001
            pass
    return shortcut


class ToolTip:
    """Small delayed tooltip for Tk/ttk widgets."""

    def __init__(self, widget, text: str, delay: int = 400) -> None:
        self.widget = widget
        self.text = text
        self.delay = delay
        self.tip: tk.Toplevel | None = None
        self.job: str | None = None
        widget.bind("<Enter>", self._schedule, add="+")
        widget.bind("<Leave>", self._cancel, add="+")
        widget.bind("<ButtonPress>", self._cancel, add="+")
        widget.bind("<Destroy>", self._cancel, add="+")

    def _schedule(self, _event=None) -> None:
        self._cancel()
        if not self.text:
            return
        try:
            self.job = self.widget.after(self.delay, self._show)
        except tk.TclError:
            pass

    def _show(self) -> None:
        if self.tip is not None or not self.text:
            return
        try:
            x = self.widget.winfo_rootx() + 8
            y = self.widget.winfo_rooty() + self.widget.winfo_height() + 6
            tip = tk.Toplevel(self.widget)
            tip.wm_overrideredirect(True)
            tip.attributes("-topmost", True)
            label = tk.Label(
                tip,
                text=self.text,
                justify="left",
                background="#0f172a",
                foreground="#ffffff",
                padx=9,
                pady=6,
                wraplength=360,
                font=("Segoe UI", 9),
                relief="solid",
                borderwidth=1,
            )
            label.pack()
            tip.update_idletasks()
            sw = tip.winfo_screenwidth()
            sh = tip.winfo_screenheight()
            x = max(4, min(x, sw - tip.winfo_width() - 4))
            y = max(4, min(y, sh - tip.winfo_height() - 4))
            tip.geometry(f"+{x}+{y}")
            self.tip = tip
        except tk.TclError:
            self.tip = None

    def _cancel(self, _event=None) -> None:
        if self.job is not None:
            try:
                self.widget.after_cancel(self.job)
            except tk.TclError:
                pass
            self.job = None
        if self.tip is not None:
            try:
                self.tip.destroy()
            except tk.TclError:
                pass
            self.tip = None


class ReleaseNotesWindow(tk.Toplevel):
    def __init__(self, parent: tk.Misc, comp: dict, rel: dict) -> None:
        super().__init__(parent)
        self.title(f"Что нового — {comp['name']} {rel.get('tag')}")
        self.geometry("780x600")
        self.minsize(640, 420)
        self.configure(bg="#f4f6fb")
        ttk.Label(self, text=f"{comp['name']} {rel.get('tag')}", font=("Segoe UI", 15, "bold")).pack(anchor="w", padx=20, pady=(16, 2))
        date = str(rel.get("published_at") or "")[:10]
        ttk.Label(self, text=(f"Опубликовано: {date}" if date else ""), font=("Segoe UI", 9)).pack(anchor="w", padx=20, pady=(0, 8))
        box = scrolledtext.ScrolledText(
            self,
            wrap="word",
            bg="#ffffff",
            fg="#0f172a",
            insertbackground="#0f172a",
            relief="solid",
            borderwidth=1,
            font=("Segoe UI", 9),
        )
        box.pack(fill="both", expand=True, padx=20, pady=(0, 10))
        box.insert("1.0", str(rel.get("body") or "Описание релиза не заполнено."))
        box.configure(state="disabled")
        buttons = ttk.Frame(self, padding=(20, 0, 20, 14))
        buttons.pack(fill="x")
        if rel.get("html_url"):
            ttk.Button(buttons, text="Открыть на GitHub", command=lambda: webbrowser.open(str(rel["html_url"]))).pack(side="left")
        ttk.Button(buttons, text="Закрыть", command=self.destroy).pack(side="right")
        center_window(self, 780, 600)


class ComponentsPanel(ttk.Frame):
    def __init__(self, parent: tk.Misc, app: "InstallerApp") -> None:
        super().__init__(parent)
        self.app = app
        self.standalone = True
        self.project = app.project
        self.q: "queue.Queue[tuple[str, object]]" = queue.Queue()
        self.releases: dict[str, list[dict]] = {}
        self.current = load_component_versions(self.project)
        self.pr54_default = load_local_patches(self.project).get("pr54", True)
        self.version_source = "локальные данные установщика"
        self._load_remote_state()
        self.rows: dict[str, dict] = {}
        self.busy = False
        self._build()
        self.after(100, self._poll)
        self._fetch()

    def _load_remote_state(self) -> None:
        if self.app.install_mode != "docker" or not self.app.remote_cfg:
            return
        backend = RemoteBackend(self.app.remote_cfg)
        try:
            backend.connect()
            if backend.exists("components.json"):
                raw = json.loads(backend.read_text("components.json"))
                for comp in COMPONENT_DEFS:
                    key = comp["key"]
                    if backend.exists(comp["target"]) and raw.get(key):
                        self.current[key] = str(raw[key])
                    else:
                        self.current[key] = "—"
                self.version_source = "данные удалённого сервера"
            else:
                for comp in COMPONENT_DEFS:
                    self.current[comp["key"]] = "—"
                self.version_source = "данные удалённого сервера"
            if backend.exists("local_patches.json"):
                try:
                    raw_patch = json.loads(backend.read_text("local_patches.json"))
                    self.pr54_default = bool(raw_patch.get("pr54", True))
                except (OSError, ValueError):
                    pass
        except Exception:  # noqa: BLE001
            pass
        finally:
            backend.close()

    def _build(self) -> None:
        ttk.Label(
            self,
            text="Обновления PS5 Jailbreak" if self.standalone else "Компоненты и версии",
            font=("Segoe UI", 16, "bold"),
        ).pack(anchor="w", padx=20, pady=(16, 2))
        ttk.Label(
            self,
            text="Выберите версию и нажмите «Установить». Список версий загружается с GitHub (нужен интернет на компьютере).",
            wraplength=840,
        ).pack(anchor="w", padx=20, pady=(0, 4))
        ttk.Label(
            self,
            text=f"Текущие версии: {self.version_source}",
            font=("Segoe UI", 8),
        ).pack(anchor="w", padx=20, pady=(0, 2))
        ttk.Label(
            self,
            text=f"Цель: {self.app.target_var.get()}",
            font=("Segoe UI", 8),
        ).pack(anchor="w", padx=20, pady=(0, 8))

        grid = ttk.Frame(self, padding=(20, 0, 20, 0))
        grid.pack(fill="x")
        headers = ("Компонент", "Установлено", "Последняя", "Версия", "Что нового", "")
        for col, text in enumerate(headers):
            ttk.Label(grid, text=text, font=("Segoe UI", 9, "bold")).grid(row=0, column=col, sticky="w", padx=(0, 12), pady=(0, 6))

        for i, comp in enumerate(COMPONENT_DEFS, start=1):
            key = comp["key"]
            cur = self.current.get(key, comp["default"])
            ttk.Label(grid, text=comp["name"], font=("Segoe UI", 10, "bold")).grid(row=i, column=0, sticky="w", padx=(0, 12), pady=6)
            cur_var = tk.StringVar(value=cur)
            latest_var = tk.StringVar(value="—")
            self.rows[key] = {"current_var": cur_var, "latest_var": latest_var}  # type: ignore[assignment]
            ttk.Label(grid, textvariable=cur_var).grid(row=i, column=1, sticky="w", padx=(0, 12), pady=6)
            ttk.Label(grid, textvariable=latest_var).grid(row=i, column=2, sticky="w", padx=(0, 12), pady=6)
            combo = ttk.Combobox(grid, state="readonly", width=24, values=[])
            combo.grid(row=i, column=3, sticky="w", padx=(0, 12), pady=6)
            info = ttk.Button(grid, text="Что нового", command=lambda k=key: self._show_notes(k))
            ToolTip(info, f"Показать исправления выбранной версии {comp['name']} с GitHub.")
            info.grid(row=i, column=4, sticky="e", padx=(0, 8), pady=6)
            button = ttk.Button(grid, text="Установить", command=lambda k=key: self._install(k))
            ToolTip(button, f"Скачать {comp['name']} выбранной версии и применить на текущей установке.")
            if comp.get("local_only"):
                button.configure(text="В комплекте", state="disabled")
                ToolTip(button, "PM NG 0.7.8 с патчем 14.40/14.42 уже в серверном бандле. Обновление с upstream отключено.")
            button.grid(row=i, column=5, sticky="e", pady=6)
            self.rows[key].update({"combo": combo, "button": button, "info": info})  # type: ignore[arg-type]

        page_row = len(COMPONENT_DEFS) + 1
        page_available = (self.project / "patches" / "pr54").is_dir()
        page_enabled = self.pr54_default and page_available
        self.page_current_var = tk.StringVar(value=self._page_label(page_enabled))
        ttk.Label(grid, text="ElNino WebKit-страница", font=("Segoe UI", 10, "bold")).grid(row=page_row, column=0, sticky="w", padx=(0, 12), pady=6)
        ttk.Label(grid, textvariable=self.page_current_var).grid(row=page_row, column=1, sticky="w", padx=(0, 12), pady=6)
        ttk.Label(grid, text="—").grid(row=page_row, column=2, sticky="w", padx=(0, 12), pady=6)
        upstream_label = f"upstream {ELNINO_PAGE_COMMIT} (без патча)"
        page_values = ["PR #54 (локальный, рекомендуется)", upstream_label] if page_available else [upstream_label]
        self.page_choice_var = tk.StringVar(value=page_values[0] if page_enabled else page_values[-1])
        page_combo = ttk.Combobox(grid, state="readonly", textvariable=self.page_choice_var, width=38, values=page_values)
        page_combo.grid(row=page_row, column=3, sticky="w", padx=(0, 12), pady=6)
        page_btn = ttk.Button(grid, text="Применить", command=self._apply_page, state="normal" if page_available else "disabled")
        ToolTip(page_btn, "Применить выбранный вариант серверной страницы ElNino на текущей установке.")
        page_btn.grid(row=page_row, column=5, sticky="e", pady=6)

        grid.columnconfigure(3, weight=1)
        ttk.Label(
            self,
            text=(
                f"ElNino WebKit-страница: upstream — исходная страница из коммита {ELNINO_PAGE_COMMIT} без локальных исправлений; "
                "это не номер версии. PR #54 — тот же базовый коммит с повторными попытками при P12FD_ENTRY_MISS "
                "(рекомендуется до официального исправления) и только этими локальными изменениями. "
                "Выбор применяется к серверной странице первого запуска; встроенная страница официального ElNino Autoloader 1.0.8 не меняется."
            ),
            wraplength=810,
            justify="left",
            font=("Segoe UI", 8),
        ).pack(anchor="w", padx=20, pady=(10, 0))

        self.status_var = tk.StringVar(value="Загрузка версий…")
        status = ttk.Frame(self, padding=(20, 10, 20, 0))
        status.pack(fill="x")
        ttk.Label(status, textvariable=self.status_var, wraplength=760).pack(side="left")
        self.progress = ttk.Progressbar(status, mode="indeterminate", length=100)
        self.progress.pack(side="right", padx=(8, 0))

        buttons = ttk.Frame(self, padding=(20, 10, 20, 0))
        buttons.pack(fill="x")
        self.refresh_btn = ttk.Button(buttons, text="Проверить версии", command=self._fetch)
        ToolTip(self.refresh_btn, "Заново запросить релизы с GitHub.")
        self.refresh_btn.pack(side="left")
        self.details_btn = ttk.Button(buttons, text="Подробности", command=self._toggle_log)
        ToolTip(self.details_btn, "Показать или скрыть технический журнал загрузки версий.")
        self.details_btn.pack(side="left", padx=(8, 0))
        close_btn = ttk.Button(buttons, text="Назад", command=self.app._show_overview)
        ToolTip(close_btn, "Вернуться на обзор установки.")
        close_btn.pack(side="right")

        self.log = scrolledtext.ScrolledText(
            self,
            height=8,
            bg="#0f172a",
            fg="#e2e8f0",
            insertbackground="#e2e8f0",
            relief="flat",
            font=("Consolas", 9),
            state="disabled",
        )

    def _log(self, text: str) -> None:
        self.log.configure(state="normal")
        self.log.insert("end", text + "\n")
        self.log.see("end")
        self.log.configure(state="disabled")
        try:
            self.app.append_log(text)
        except Exception:  # noqa: BLE001
            pass

    def _toggle_log(self) -> None:
        if self.log.winfo_manager():
            self.log.pack_forget()
            self.details_btn.configure(text="Подробности")
        else:
            self.log.pack(fill="both", expand=True, padx=20, pady=(10, 16))
            self.details_btn.configure(text="Скрыть подробности")

    def _poll(self) -> None:
        try:
            while True:
                kind, value = self.q.get_nowait()
                if kind == "releases":
                    key, rels = value  # type: ignore[misc]
                    self.releases[key] = rels
                    row = self.rows[key]
                    combo = row["combo"]
                    current = row["current_var"].get()
                    tags = [r["tag"] for r in rels]
                    row["latest_var"].set(tags[0] if tags else "—")
                    if current and current not in tags:
                        tags.append(current)
                    combo.configure(values=tags)
                    if tags:
                        combo.set(current if current in tags else tags[0])
                elif kind == "log":
                    self._log(str(value))
                elif kind == "status":
                    self.status_var.set(str(value))
                elif kind == "updated":
                    key, tag, message = value  # type: ignore[misc]
                    self.current[key] = tag
                    self.rows[key]["current_var"].set(tag)
                    self._log(message)
                elif kind == "done":
                    self.busy = False
                    self.progress.stop()
                    self.refresh_btn.configure(state="normal")
                    for row in self.rows.values():
                        row["button"].configure(state="normal")
        except queue.Empty:
            pass
        self.after(100, self._poll)

    def _fetch(self) -> None:
        if self.busy:
            return
        self.busy = True
        self.refresh_btn.configure(state="disabled")
        for row in self.rows.values():
            row["button"].configure(state="disabled")
        self.status_var.set("Загрузка версий с GitHub…")
        self.progress.start(10)

        def work() -> None:
            try:
                for comp in COMPONENT_DEFS:
                    key = comp["key"]
                    try:
                        rels = fetch_component_releases(comp)
                        self.q.put(("releases", (key, rels)))
                        self.q.put(("log", f"{comp['name']}: найдено версий {len(rels)}"))
                    except Exception as exc:  # noqa: BLE001
                        self.q.put(("log", f"{comp['name']}: ошибка GitHub — {exc}"))
            finally:
                self.q.put(("status", "Версии загружены. Можно выбирать и устанавливать."))
                self.q.put(("done", None))

        threading.Thread(target=work, daemon=True).start()

    def _show_notes(self, key: str) -> None:
        comp = next(c for c in COMPONENT_DEFS if c["key"] == key)
        tag = self.rows[key]["combo"].get().strip()
        rel = next((r for r in self.releases.get(key, []) if r["tag"] == tag), None)
        if not rel:
            messagebox.showinfo("Что нового", f"Для версии {tag or '—'} нет загруженных описаний. Нажмите «Проверить версии».", parent=self)
            return
        ReleaseNotesWindow(self, comp, rel)

    def _page_label(self, enabled: bool) -> str:
        return "PR #54 (локальный)" if enabled else f"upstream ({ELNINO_PAGE_COMMIT})"

    def _apply_page(self) -> None:
        selected = self.page_choice_var.get()
        enabled = selected.startswith("PR")
        if self.app.install_mode == "docker" and self.app.remote_cfg and not self.app._ensure_remote_credentials():
            return
        try:
            apply_pr54(self.project, enabled)
            if self.app.remote_cfg:
                self._log("Синхронизация ElNino-страницы с удалённым сервером…")
                self.app.sync_remote_pr54(enabled)
            self.pr54_default = enabled
            self.page_current_var.set(self._page_label(enabled))
            if enabled:
                self._log("ElNino-страница: включён локальный PR #54 (ретраи при P12FD_ENTRY_MISS).")
            else:
                self._log("ElNino-страница: выбран upstream без локального патча.")
            self._log("Изменение серверной страницы применяется без пересборки образа; встроенная страница Autoloader 1.0.8 не меняется.")
        except Exception as exc:  # noqa: BLE001
            self._log(f"ОШИБКА применения ElNino-страницы: {exc}")
            messagebox.showerror("ElNino-страница", str(exc), parent=self)

    def _install(self, key: str) -> None:
        if self.busy:
            return
        comp = next(c for c in COMPONENT_DEFS if c["key"] == key)
        tag = self.rows[key]["combo"].get().strip()
        rel = next((r for r in self.releases.get(key, []) if r["tag"] == tag), None)
        if not tag or not rel:
            messagebox.showerror("Компоненты", "Сначала выберите версию из списка.", parent=self)
            return
        if comp.get("local_only"):
            messagebox.showinfo(
                comp["name"],
                "Эта версия уже входит в бандл с патчем 14.40/14.42. Обновление с upstream отключено, чтобы не установить непропатченный PM NG и не получить белый экран.",
                parent=self,
            )
            return
        if self.app.install_mode == "native" and key == "ps5upload":
            messagebox.showinfo(
                "PS5Upload",
                "В native-режиме движок PS5Upload обновляется вместе с новым бандлом. Отдельное обновление helper доступно в Docker-режиме.",
                parent=self,
            )
            return
        if self.app.install_mode == "docker" and self.app.remote_cfg and not self.app._ensure_remote_credentials():
            return
        if not messagebox.askyesno(
            "Обновить компонент",
            f"Установить {comp['name']} {tag}?\n\n{comp.get('note', '')}",
            parent=self,
        ):
            return

        self.busy = True
        self.progress.start(10)
        self.refresh_btn.configure(state="disabled")
        for row in self.rows.values():
            row["button"].configure(state="disabled")

        def work() -> None:
            try:
                target = self.project / comp["target"]
                self.q.put(("log", f"Скачивание {comp['name']} {tag}…"))
                size = download_component(rel["asset_url"], target)
                self.q.put(("log", f"Сохранено {target.name} ({size} байт)"))
                self.current[key] = tag
                save_component_versions(self.project, self.current)
                msg = f"{comp['name']} {tag} установлен. {comp.get('note', '')}"
                if self.app.install_mode == "docker" and self.app.remote_cfg:
                    self.q.put(("log", "Синхронизация компонента с удалённым сервером…"))
                    self.app.sync_remote_component(comp, tag)
                    msg += " Синхронизировано с удалённым сервером."
                if comp.get("env_tag") and self.app.install_mode != "native" and not self.app.remote_cfg:
                    ver = tag[1:] if tag.startswith("v") else tag
                    env_path = self.project / ".env"
                    update_env_value(env_path, "PS5UPLOAD_TAG", ver)
                    env = os.environ.copy()
                    env.update(read_env(env_path))
                    env.setdefault("PS5UPLOAD_TAG", ver)
                    ok, docker_msg = docker_ready()
                    pref, _ = compose_prefix()
                    if ok and pref:
                        self.q.put(("log", "Обновление контейнера PS5Upload…"))
                        rc, out = run_capture(
                            pref
                            + [
                                "-p",
                                "ps5-jailbreak",
                                "-f",
                                str(self.project / PROJECT_FILE),
                                "up",
                                "-d",
                                "ps5upload",
                            ],
                            timeout=300,
                            env=env,
                        )
                        for line in out.splitlines()[-15:]:
                            self.q.put(("log", line))
                        if rc != 0:
                            raise RuntimeError(f"Не удалось перезапустить PS5Upload (код {rc}).")
                        msg += " Движок PS5Upload перезапущен."
                    else:
                        msg += " Docker сейчас недоступен; движок подхватит версию при следующем запуске."
                self.q.put(("updated", (key, tag, msg)))
            except Exception as exc:  # noqa: BLE001
                self.q.put(("log", f"ОШИБКА: {exc}"))
            finally:
                self.q.put(("done", None))

        threading.Thread(target=work, daemon=True).start()


class RemoteDialog(tk.Toplevel):
    def __init__(self, app: "InstallerApp") -> None:
        super().__init__(app.window)
        self.app = app
        saved = load_remote_config(app.project)
        self.title("Удалённый сервер")
        self.geometry("620x485")
        self.resizable(False, False)
        self.transient(app.window)
        self.configure(bg="#f4f6fb")
        self.host_var = tk.StringVar(value=saved.host)
        self.port_var = tk.StringVar(value=str(saved.port))
        self.user_var = tk.StringVar(value=saved.user)
        self._existing_remote_id = None
        for inst in app.store.instances():
            if inst.get("kind") == "remote" and inst.get("host") == saved.host and inst.get("user") == saved.user:
                self._existing_remote_id = inst.get("id")
                break
        saved_pw = load_password(self._existing_remote_id) if self._existing_remote_id else ""
        self.password_var = tk.StringVar(value=saved_pw)
        self.remember_var = tk.BooleanVar(value=bool(saved_pw))
        self.key_var = tk.StringVar(value=saved.key_path)
        self.dir_var = tk.StringVar(value=saved.remote_dir)
        self.status_var = tk.StringVar(value="")
        self.q: "queue.Queue[tuple[bool, str, bool]]" = queue.Queue()
        self.busy = False
        self.buttons: list[ttk.Button] = []

        ttk.Label(self, text="Удалённый Docker-сервер", font=("Segoe UI", 16, "bold")).pack(anchor="w", padx=20, pady=(16, 2))
        ttk.Label(
            self,
            text="Установщик подключится по SSH, загрузит приложение и запустит docker compose на удалённом сервере.",
            wraplength=570,
        ).pack(anchor="w", padx=20, pady=(0, 10))

        form = ttk.Frame(self, padding=(20, 0, 20, 0))
        form.pack(fill="x")
        fields = [
            ("SSH-хост (IP/домен):", self.host_var, False),
            ("SSH-порт:", self.port_var, False),
            ("Пользователь:", self.user_var, False),
            ("SSH-пароль:", self.password_var, True),
        ]
        for i, (label, var, secret) in enumerate(fields):
            ttk.Label(form, text=label).grid(row=i, column=0, sticky="w", pady=5, padx=(0, 12))
            ttk.Entry(form, textvariable=var, width=38, show="•" if secret else "").grid(row=i, column=1, sticky="w", pady=5)
        ttk.Label(form, text="Ключ (необязательно):").grid(row=4, column=0, sticky="w", pady=5, padx=(0, 12))
        ttk.Entry(form, textvariable=self.key_var, width=38).grid(row=4, column=1, sticky="w", pady=5)
        ttk.Button(form, text="Обзор…", command=self._browse_key).grid(row=4, column=2, padx=(8, 0))
        ttk.Label(form, text="Каталог на сервере:").grid(row=5, column=0, sticky="w", pady=5, padx=(0, 12))
        ttk.Entry(form, textvariable=self.dir_var, width=38).grid(row=5, column=1, sticky="w", pady=5)
        if os.name == "nt":
            remember_text = "Запомнить SSH-пароль (шифрованно, Windows)"
        elif can_save_password():
            remember_text = "Запомнить SSH-пароль (системный keyring)"
        else:
            remember_text = "Запомнить SSH-пароль (хранилище недоступно)"
        self.remember_check = ttk.Checkbutton(
            self,
            text=remember_text,
            variable=self.remember_var,
            state="normal" if can_save_password() else "disabled",
        )
        self.remember_check.pack(anchor="w", padx=20, pady=(8, 0))
        ToolTip(self.remember_check, "Сохранить пароль для этого сервера в защищённом хранилище ОС (Windows DPAPI или системный keyring). По умолчанию выключено.")

        ttk.Label(
            self,
            text=(
                "По умолчанию пароль не сохраняется на диск; его можно запомнить на Windows в зашифрованном виде (DPAPI). Можно использовать SSH-ключ. "
                "При подключении установщик проверит Docker и Compose; если их нет, предложит установить автоматически (нужен root). "
                "IP для DNS PS5 возьмите из поля «IP этого компьютера / сервера»."
            ),
            wraplength=570,
            font=("Segoe UI", 8),
        ).pack(anchor="w", padx=20, pady=(10, 6))

        buttons = ttk.Frame(self, padding=(20, 10, 20, 0))
        buttons.pack(fill="x")
        btn_connect = ttk.Button(buttons, text="Подключить и использовать", style="Accent.TButton", command=self._use_remote)
        btn_connect.pack(side="left")
        btn_disable = ttk.Button(buttons, text="Отключить удалённый режим", command=self._disable_remote)
        btn_disable.pack(side="left", padx=(8, 0))
        btn_cancel = ttk.Button(buttons, text="Отмена", command=self.destroy)
        btn_cancel.pack(side="right")
        self.buttons = [btn_connect, btn_disable, btn_cancel]
        ttk.Label(self, textvariable=self.status_var, wraplength=570, font=("Segoe UI", 9, "bold")).pack(anchor="w", padx=20, pady=(10, 0))
        self.protocol("WM_DELETE_WINDOW", self._on_close)
        center_window(self, 620, 485)

    def _on_close(self) -> None:
        if not self.busy:
            self.destroy()

    def _browse_key(self) -> None:
        p = filedialog.askopenfilename(parent=self, title="Приватный SSH-ключ")
        if p:
            self.key_var.set(p)

    def _use_remote(self) -> None:
        host = self.host_var.get().strip()
        try:
            port = int(self.port_var.get().strip() or "22")
            if not 1 <= port <= 65535:
                raise ValueError
        except ValueError:
            messagebox.showerror("Удалённый сервер", "Некорректный SSH-порт.", parent=self)
            return
        user = self.user_var.get().strip()
        remote_dir = self.dir_var.get().strip()
        key_path = self.key_var.get().strip()
        password = self.password_var.get()
        if not host or not user or not remote_dir:
            messagebox.showerror("Удалённый сервер", "Заполните хост, пользователя и каталог.", parent=self)
            return
        if not remote_dir.startswith("/"):
            messagebox.showerror("Удалённый сервер", "Каталог на сервере должен начинаться с / (например /root/ps5-jailbreak).", parent=self)
            return
        if not key_path and not password:
            messagebox.showerror("Удалённый сервер", "Укажите SSH-пароль или приватный ключ.", parent=self)
            return
        cfg = RemoteConfig(host=host, port=port, user=user, password=password, key_path=key_path, remote_dir=remote_dir)
        backend = RemoteBackend(cfg)
        installed = False
        try:
            self.app._log(f"Подключение к {user}@{host}:{port}…")
            backend.connect()
            ok, msg = backend.docker_ready()
            if ok:
                installed = backend.exists(".env")
        except Exception as exc:  # noqa: BLE001
            messagebox.showerror("Удалённый сервер", f"Не удалось подключиться: {exc}", parent=self)
            return
        finally:
            backend.close()
        if not ok:
            if not messagebox.askyesno(
                "Docker не найден",
                f"{msg}\n\nУстановить Docker Engine + Compose автоматически на этом сервере?\n\n"
                "Нужен root; установка может занять 1–3 минуты.",
                parent=self,
            ):
                return
            self._start_docker_install(cfg, password)
            return
        self._finish_remote(cfg, password, installed, msg)

    def _set_busy(self, busy: bool) -> None:
        self.busy = busy
        state = "disabled" if busy else "normal"
        for button in self.buttons:
            button.configure(state=state)

    def _start_docker_install(self, cfg: RemoteConfig, password: str) -> None:
        self._set_busy(True)
        self.status_var.set("Установка Docker Engine + Compose на сервере…")
        self._pending_cfg = cfg
        self._pending_password = password

        def work() -> None:
            backend = RemoteBackend(cfg)
            try:
                backend.connect()
                ok, msg = backend.install_docker()
                installed = False
                if ok:
                    ok2, msg2 = backend.docker_ready()
                    ok, msg = ok2, msg2
                    installed = backend.exists(".env")
            except Exception as exc:  # noqa: BLE001
                ok, msg, installed = False, str(exc), False
            finally:
                backend.close()
            self.q.put((ok, msg, installed))

        threading.Thread(target=work, daemon=True).start()
        self.after(100, self._poll_docker_install)

    def _poll_docker_install(self) -> None:
        try:
            ok, msg, installed = self.q.get_nowait()
        except queue.Empty:
            if self.busy:
                self.after(100, self._poll_docker_install)
            return
        self._set_busy(False)
        if not ok:
            self.status_var.set("Docker не установлен.")
            messagebox.showerror("Установка Docker", msg, parent=self)
            return
        self.status_var.set("Docker готов — можно устанавливать.")
        cfg = self._pending_cfg
        password = self._pending_password
        if not installed:
            messagebox.showinfo("Docker готов", "Docker установлен и работает. Теперь можно нажать «Установить / запустить».", parent=self)
        self._finish_remote(cfg, password, installed, msg)

    def _finish_remote(self, cfg: RemoteConfig, password: str, installed: bool, msg: str) -> None:
        if valid_ipv4(cfg.host):
            self.app.server_var.set(cfg.host)
        self.app.remote_cfg = cfg
        save_remote_config(self.app.project, cfg)
        instance_id = self.app.store.upsert_remote(
            host=cfg.host,
            port=cfg.port,
            user=cfg.user,
            key_path=cfg.key_path,
            remote_dir=cfg.remote_dir,
            server_ip=self.app.server_var.get().strip(),
            ps5_ip=self.app.ps5_var.get().strip(),
            installed=installed,
        )
        self.app.remote_passwords[instance_id] = password
        if can_save_password():
            if password and self.remember_var.get():
                save_password(instance_id, password)
            else:
                delete_password(instance_id)
        self.app.activate_instance(instance_id, password=password)
        self.app._apply_docker_state(True, msg)
        self.app._update_target_ui()
        self.app._log(f"Сервер добавлен в установки: {cfg.user}@{cfg.host}:{cfg.port}, каталог {cfg.remote_dir}")
        self.app._show_overview()
        self.destroy()

    def _disable_remote(self) -> None:
        self.app.remote_cfg = None
        self.app._log("Удалённый режим отключён; используется локальный Docker.")
        self.destroy()
        self.app.activate_instance("local")


class InstancesPanel(ttk.Frame):
    def __init__(self, parent: tk.Misc, app: "InstallerApp") -> None:
        super().__init__(parent)
        self.app = app
        ttk.Label(self, text="Мои установки", font=("Segoe UI", 16, "bold")).pack(anchor="w", padx=20, pady=(16, 2))
        ttk.Label(
            self,
            text="Выберите установку, чтобы работать с ней. «Новый сервер» добавит ещё один удалённый Docker-хост.",
            wraplength=840,
        ).pack(anchor="w", padx=20, pady=(0, 10))

        wrap = ttk.Frame(self, padding=(20, 0, 20, 0))
        wrap.pack(fill="both", expand=True)
        columns = ("name", "kind", "address", "server", "dir", "status")
        self.tree = ttk.Treeview(wrap, columns=columns, show="headings", height=9)
        headings = {
            "name": "Установка",
            "kind": "Тип",
            "address": "Адрес",
            "server": "DNS PS5",
            "dir": "Каталог",
            "status": "Статус",
        }
        widths = {"name": 150, "kind": 80, "address": 180, "server": 120, "dir": 170, "status": 150}
        for col in columns:
            self.tree.heading(col, text=headings[col])
            self.tree.column(col, width=widths[col], anchor="w")
        self.tree.pack(side="left", fill="both", expand=True)
        scroll = ttk.Scrollbar(wrap, orient="vertical", command=self.tree.yview)
        scroll.pack(side="right", fill="y")
        self.tree.configure(yscrollcommand=scroll.set)
        self.tree.bind("<Double-1>", lambda _e: self._use_selected())

        buttons = ttk.Frame(self, padding=(20, 12, 20, 0))
        buttons.pack(fill="x")
        ttk.Button(buttons, text="Использовать выбранную", style="Accent.TButton", command=self._use_selected).pack(side="left")
        ttk.Button(buttons, text="Новый сервер…", command=self._new_server).pack(side="left", padx=(8, 0))
        ttk.Button(buttons, text="Локальный ПК", command=self._use_local).pack(side="left", padx=(8, 0))
        ttk.Button(buttons, text="Убрать из списка", command=self._remove_selected).pack(side="left", padx=(8, 0))
        ttk.Button(buttons, text="Назад", command=self.app._show_overview).pack(side="right")
        ttk.Label(
            self,
            text="«Убрать из списка» не удаляет сервис на сервере. Для удаления выберите установку и нажмите «Удалить установку» в главном окне.",
            wraplength=840,
            font=("Segoe UI", 8),
        ).pack(anchor="w", padx=20, pady=(8, 14))
        self._reload()

    def _reload(self) -> None:
        for item in self.tree.get_children():
            self.tree.delete(item)
        active = self.app.store.active_id()
        for inst in self.app.store.instances():
            iid = str(inst.get("id"))
            kind = "Локальный" if inst.get("kind") == "local" else "SSH"
            address = "Этот ПК" if inst.get("kind") == "local" else f"{inst.get('user')}@{inst.get('host')}:{inst.get('port')}"
            server = str(inst.get("server_ip") or "—")
            directory = "—" if inst.get("kind") == "local" else str(inst.get("remote_dir") or "—")
            status = ("● " if iid == active else "") + ("установлено" if inst.get("installed") else "не установлено")
            self.tree.insert("", "end", iid=iid, values=(inst.get("name"), kind, address, server, directory, status))
        if active in self.tree.get_children():
            self.tree.selection_set(active)
            self.tree.focus(active)

    def _use_selected(self) -> None:
        sel = self.tree.selection()
        if not sel:
            messagebox.showinfo("Установки", "Выберите установку в списке.", parent=self)
            return
        self.app.activate_instance(sel[0])
        self.app._show_overview()

    def _use_local(self) -> None:
        self.app.activate_instance("local")
        self.app._show_overview()

    def _new_server(self) -> None:
        self.app._open_remote_dialog()

    def _remove_selected(self) -> None:
        sel = self.tree.selection()
        if not sel:
            return
        instance_id = sel[0]
        if instance_id == "local":
            messagebox.showinfo("Установки", "Локальную установку нельзя убрать из списка.", parent=self)
            return
        if not messagebox.askyesno(
            "Убрать из списка",
            "Убрать этот сервер из списка установок?\n\nСервис на сервере и его данные не будут удалены.",
            parent=self,
        ):
            return
        was_active = self.app.store.active_id() == instance_id
        self.app.store.remove(instance_id)
        if was_active:
            self.app.activate_instance("local")
        self._reload()


class ModeDialog(tk.Toplevel):
    def __init__(self, app: "InstallerApp") -> None:
        super().__init__(app.window)
        self.app = app
        self.title("Режим работы")
        self.geometry("620x360")
        self.resizable(False, False)
        self.grab_set()
        self.configure(bg="#f4f6fb")
        ttk.Label(self, text="Как запускать PS5 Jailbreak?", font=("Segoe UI", 16, "bold")).pack(anchor="w", padx=24, pady=(22, 4))
        ttk.Label(self, text="Выберите один раз — потом можно поменять в левом меню.", font=("Segoe UI", 9)).pack(anchor="w", padx=24, pady=(0, 16))
        cards = ttk.Frame(self, padding=(24, 0, 24, 0))
        cards.pack(fill="x")
        docker = ttk.LabelFrame(cards, text="Docker", padding=12)
        docker.pack(side="left", fill="both", expand=True, padx=(0, 8))
        ttk.Label(docker, text="Локальный Docker или удалённый сервер.\nВсе обновления, установки и удалённый режим.", wraplength=240, justify="left").pack(anchor="w", pady=(0, 12))
        ttk.Button(docker, text="Выбрать Docker", style="Accent.TButton", command=lambda: app._choose_mode("docker", self)).pack(anchor="w")
        native = ttk.LabelFrame(cards, text=native_service_name(), padding=12)
        native.pack(side="left", fill="both", expand=True, padx=(8, 0))
        ttk.Label(native, text="Без Docker. Офлайн-служба на этом ПК.\nНужны права администратора и свободный порт 53.", wraplength=240, justify="left").pack(anchor="w", pady=(0, 12))
        ttk.Button(native, text="Выбрать службу", command=lambda: app._choose_mode("native", self)).pack(anchor="w")
        ttk.Label(self, text="Если закроете окно, приложение закроется. Режим выберете при следующем запуске.", font=("Segoe UI", 8)).pack(anchor="w", padx=24, pady=(16, 0))
        self.protocol("WM_DELETE_WINDOW", app._close_from_mode_choice)
        center_window(self, 620, 360)


class InstallerApp:
    def __init__(self) -> None:
        self.project = project_root()
        self.compose_file = self.project / PROJECT_FILE
        self.q: "queue.Queue[tuple[str, object]]" = queue.Queue()
        self.busy = False
        self.docker_ok = False
        self.compose_cmd: list[str] | None = None
        self.remote_cfg: RemoteConfig | None = None
        self.remote_passwords: dict[str, str] = {}
        self.store = InstanceStore(self.project)
        saved_mode = load_install_mode()
        self.install_mode = saved_mode or "docker"
        self.mode_was_chosen = bool(saved_mode)
        if not self.mode_was_chosen:
            inferred = self._infer_existing_mode()
            if inferred:
                self.install_mode = inferred
                self.mode_was_chosen = True
                save_install_mode(inferred)
        self.start_in_updates = "--updates" in sys.argv
        self.service_running = False
        self.service_state = "unknown"
        self.action_buttons: dict[str, ttk.Button] = {}
        self.buttons: list[ttk.Button] = []

        self.window = tk.Tk()
        if self.start_in_updates or not self.mode_was_chosen:
            self.window.withdraw()
        self.window.title(APP_TITLE)
        self.window.geometry("1120x820")
        self.window.minsize(1020, 720)
        self.window.configure(bg="#f4f6fb")
        self._set_icon()
        self._set_dpi()

        env = read_env(self.project / ".env")
        active_instance = self.store.active()
        if active_instance.get("kind") == "remote":
            host = str(active_instance.get("host") or "")
            saved_pw = load_password(str(active_instance.get("id") or ""))
            self.remote_cfg = RemoteConfig(
                host=host,
                port=int(active_instance.get("port") or 22),
                user=str(active_instance.get("user") or "root"),
                password=saved_pw,
                key_path=str(active_instance.get("key_path") or ""),
                remote_dir=str(active_instance.get("remote_dir") or "/root/ps5-jailbreak"),
            )
            if saved_pw:
                self.remote_passwords[str(active_instance.get("id"))] = saved_pw
            server_default = str(active_instance.get("server_ip") or (host if valid_ipv4(host) else "") or env.get("SERVER_IP") or local_ipv4())
            ps5_default = str(active_instance.get("ps5_ip") or env.get("PS5_IP") or "192.168.1.50")
        else:
            server_default = env.get("SERVER_IP") or local_ipv4()
            ps5_default = env.get("PS5_IP") or "192.168.1.50"

        self.server_var = tk.StringVar(value=server_default)
        self.ps5_var = tk.StringVar(value=ps5_default)
        self.status_var = tk.StringVar(value="Проверка Docker…")
        self.mode_var = tk.StringVar(value="Режим: локальный Docker")
        self.target_var = tk.StringVar(value="Этот компьютер - локальный Docker")
        self.target_status_var = tk.StringVar(value="")
        self.config_context_var = tk.StringVar(value="Настройки применяются к: Этот компьютер")
        self.status_lbl: ttk.Label | None = None
        self.target_status_lbl: ttk.Label | None = None
        self.docker_btn: ttk.Button | None = None
        self.progress: ttk.Progressbar | None = None

        self._build_modern_ui()
        self._apply_mode_ui()
        self.window.update_idletasks()
        self._center_main_window()
        self.window.after(300, self._refresh_native_status)
        self.window.after(350, self._maybe_choose_mode)
        self.window.after(150, self._drain_queue)
        self._refresh_service_state()
        self._refresh_docker()
        self._refresh_guide_button()
        if self.start_in_updates:
            self.window.after(1100, self._open_updates_on_start)

    # ---------- UI ----------
    def _infer_existing_mode(self) -> str:
        native = self._native_service_state() in ("running", "stopped")
        docker = False
        try:
            active = self.store.active()
            if active.get("kind") == "remote":
                docker = bool(active.get("installed"))
            elif (self.project / ".env").is_file():
                docker = True
            for inst in self.store.instances():
                if inst.get("kind") == "remote" and inst.get("installed"):
                    docker = True
                    break
        except Exception:  # noqa: BLE001
            pass
        if native and not docker:
            return "native"
        if docker and not native:
            return "docker"
        return ""

    def _maybe_choose_mode(self) -> None:
        if not self.mode_was_chosen:
            ModeDialog(self)

    def _close_from_mode_choice(self) -> None:
        try:
            self.window.destroy()
        except tk.TclError:
            pass

    def _choose_mode(self, mode: str, dialog: tk.Toplevel | None = None) -> None:
        self.mode_was_chosen = True
        self._set_mode(mode)
        if dialog is not None:
            dialog.destroy()
        if self.start_in_updates:
            self._open_updates_on_start()
        else:
            self.window.deiconify()
            self.window.update_idletasks()
            self._center_main_window()
            self.window.lift()

    def _set_mode(self, mode: str) -> None:
        if mode not in ("docker", "native"):
            return
        self.install_mode = mode
        save_install_mode(mode)
        self._apply_mode_ui()
        self._show_overview()
        self._refresh_native_status()
        self._log("Выбран режим: " + (f"{native_service_name()} (без Docker)" if mode == "native" else "Docker"))

    def _apply_mode_ui(self) -> None:
        native_mode = self.install_mode == "native"
        if native_mode:
            try:
                cfg = json.loads((self.project / "native" / "native-config.json").read_text(encoding="utf-8-sig"))
                native_ps5 = str(cfg.get("ps5_ip") or "").strip()
                if valid_ipv4(native_ps5):
                    self.ps5_var.set(native_ps5)
            except (OSError, ValueError):
                pass
        self.overview_actions.pack_forget()
        self.top_new_btn.pack_forget()
        self.top_instances_btn.pack_forget()
        updates_btn = self.nav_buttons.get("updates")
        if updates_btn is not None:
            updates_btn.pack(fill="x", padx=10, pady=2)
        for key, button in self.mode_buttons.items():
            active = (key == self.install_mode)
            button.configure(bg="#2563eb" if active else "#0f172a", fg="white" if active else "#94a3b8")
        if self.current_page == "instances" and native_mode:
            self._show_overview()
        for attr in ("updates_panel", "instances_panel"):
            panel = getattr(self, attr, None)
            if panel is not None:
                panel.destroy()
                setattr(self, attr, None)
        self._refresh_advanced_visibility()
        self._update_target_ui()
        self._update_home_primary()

    def _toggle_advanced(self) -> None:
        self.advanced_open = not self.advanced_open
        self.advanced_btn.configure(text="Дополнительно ▾" if self.advanced_open else "Дополнительно ▸")
        self._refresh_advanced_visibility()

    def _refresh_advanced_visibility(self) -> None:
        for widget in (self.advanced_remote, self.advanced_docker_actions, self.docker_frame, self.overview_network, self.overview_native):
            widget.pack_forget()
        if not getattr(self, "advanced_open", False):
            return
        if self.install_mode == "native":
            self.overview_native.pack(fill="x", pady=(0, 0))
        else:
            self.advanced_remote.pack(fill="x", pady=(0, 8))
            if getattr(self, "service_state", "unknown") in ("running", "stopped"):
                self.advanced_docker_actions.pack(fill="x", pady=(0, 8))
            self.docker_frame.pack(fill="x", pady=(0, 8))
            self.overview_network.pack(fill="x")

    def _home_primary(self) -> None:
        if self.install_mode == "native":
            if self._native_service_state() == "running":
                self._stop_native_service()
            else:
                self._install_native_service()
            return
        if getattr(self, "service_state", "missing") == "running":
            self._stop()
        elif getattr(self, "service_state", "missing") == "stopped":
            self._update_service()
        else:
            self._install()

    def _update_home_primary(self) -> None:
        if not hasattr(self, "home_primary"):
            return
        if self.install_mode == "native":
            state = self._native_service_state()
            text = {"running": "Остановить", "stopped": "Запустить службу"}.get(state, "Установить службу")
            show_secondary = state == "running"
        else:
            state = getattr(self, "service_state", "missing")
            text = {"running": "Остановить", "stopped": "Запустить / обновить"}.get(state, "Установить / запустить")
            show_secondary = state == "running"
        self.home_primary.configure(text=text)
        self.home_upload.pack_forget()
        self.home_autoloader.pack_forget()
        if show_secondary:
            self.home_upload.pack(side="left", padx=(0, 8))
            self.home_autoloader.pack(side="left")
        if hasattr(self, "advanced_docker_actions"):
            self._refresh_advanced_visibility()

    def _center_main_window(self) -> None:
        width, height = 1120, 820
        screen_w = self.window.winfo_screenwidth()
        screen_h = self.window.winfo_screenheight()
        x = max(0, (screen_w - width) // 2)
        y = max(0, (screen_h - height) // 2)
        self.window.geometry(f"{width}x{height}+{x}+{y}")

    def _set_icon(self) -> None:
        for p in (
            self.project / "installer" / "icon.png",
            self.project / "web" / "site" / "project-logo.png",
            self.project / "ps5-guide" / "images" / "elnino-logo.png",
        ):
            if p.is_file():
                try:
                    self._icon = tk.PhotoImage(file=str(p))
                    self.window.iconphoto(True, self._icon)
                    return
                except tk.TclError:
                    pass

    def _set_dpi(self) -> None:
        if os.name == "nt":
            try:
                import ctypes

                ctypes.windll.shcore.SetProcessDpiAwareness(1)
            except Exception:  # noqa: BLE001
                pass

    def _build_modern_ui(self) -> None:
        style = ttk.Style(self.window)
        try:
            style.theme_use("clam")
        except tk.TclError:
            pass
        style.configure("TFrame", background="#f4f6fb")
        style.configure("TLabel", background="#f4f6fb", foreground="#0f172a")
        style.configure("TLabelframe", background="#f4f6fb")
        style.configure("TLabelframe.Label", background="#f4f6fb", font=("Segoe UI", 10, "bold"))
        style.configure("TButton", padding=(10, 6), font=("Segoe UI", 9))
        style.configure("Accent.TButton", font=("Segoe UI", 10, "bold"))
        style.configure("Danger.TButton", foreground="#b91c1c", font=("Segoe UI", 9, "bold"))
        self.window.configure(bg="#f4f6fb")

        shell = tk.Frame(self.window, bg="#0f172a")
        shell.pack(fill="both", expand=True)

        sidebar = tk.Frame(shell, bg="#0f172a", width=208)
        sidebar.pack(side="left", fill="y")
        sidebar.pack_propagate(False)
        tk.Label(sidebar, text="PS5 Jailbreak", bg="#0f172a", fg="white", font=("Segoe UI", 18, "bold")).pack(anchor="w", padx=20, pady=(22, 2))
        tk.Label(sidebar, text="Docker-установщик", bg="#0f172a", fg="#94a3b8", font=("Segoe UI", 9)).pack(anchor="w", padx=20, pady=(0, 10))
        tk.Label(sidebar, text="Режим", bg="#0f172a", fg="#64748b", font=("Segoe UI", 8)).pack(anchor="w", padx=20, pady=(0, 4))
        mode_row = tk.Frame(sidebar, bg="#0f172a")
        mode_row.pack(fill="x", padx=14, pady=(0, 16))
        self.mode_buttons: dict[str, tk.Button] = {}
        for key, label in (("docker", "Docker"), ("native", "Служба")):
            b = tk.Button(
                mode_row, text=label, relief="flat", bd=0, padx=8, pady=5,
                bg="#0f172a", fg="#94a3b8", activebackground="#1e293b", activeforeground="white",
                font=("Segoe UI", 9), cursor="hand2", command=lambda m=key: self._set_mode(m),
            )
            b.pack(side="left", fill="x", expand=True, padx=2)
            self.mode_buttons[key] = b
        self.nav_buttons: dict[str, tk.Button] = {}
        for key, label in (("overview", "Главная"), ("updates", "Обновления"), ("help", "Помощь")):
            b = tk.Button(
                sidebar,
                text=label,
                anchor="w",
                padx=20,
                pady=10,
                relief="flat",
                bd=0,
                bg="#0f172a",
                fg="#cbd5e1",
                activebackground="#1e293b",
                activeforeground="white",
                font=("Segoe UI", 10),
                cursor="hand2",
                command=lambda p=key: self._show_page(p),
            )
            b.pack(fill="x", padx=10, pady=2)
            self.nav_buttons[key] = b
        tk.Label(sidebar, text="PS5 14.00–14.42\nПрошивку не обновлять\nВ PSN не выходить", bg="#0f172a", fg="#64748b", justify="left", font=("Segoe UI", 8)).pack(side="bottom", anchor="w", padx=20, pady=18)

        right = tk.Frame(shell, bg="#f4f6fb")
        right.pack(side="left", fill="both", expand=True)
        topbar = ttk.Frame(right, padding=(22, 16, 22, 10))
        self.topbar = topbar
        topbar.pack_forget()
        tk.Label(topbar, text="Текущая установка", bg="#f4f6fb", fg="#64748b", font=("Segoe UI", 9, "bold")).pack(anchor="w")
        ttk.Label(topbar, textvariable=self.target_var, font=("Segoe UI", 14, "bold")).pack(anchor="w", pady=(2, 0))
        self.target_status_lbl = ttk.Label(topbar, textvariable=self.target_status_var, font=("Segoe UI", 9))
        self.target_status_lbl.pack(anchor="w", pady=(2, 0))
        top_buttons = ttk.Frame(topbar)
        top_buttons.place(relx=1.0, rely=0.5, anchor="e")
        btn_new = ttk.Button(top_buttons, text="+ Новый сервер", command=self._open_remote_dialog)
        btn_new.pack(side="left", padx=(0, 8))
        ToolTip(btn_new, "Добавить удалённый Docker-сервер по SSH.")
        self.buttons.append(btn_new)
        btn_instances = ttk.Button(top_buttons, text="Установки", command=self._open_instances)
        btn_instances.pack(side="left")
        ToolTip(btn_instances, "Открыть список установок.")
        self.buttons.append(btn_instances)
        self.top_new_btn = btn_new
        self.top_instances_btn = btn_instances

        self.page_area = ttk.Frame(right, padding=(22, 0, 22, 8))
        self.page_area.pack(fill="both", expand=True)
        self.pages: dict[str, ttk.Frame] = {}
        for key in ("overview", "updates", "instances", "help"):
            page = ttk.Frame(self.page_area)
            self.pages[key] = page
        self._build_overview_page(self.pages["overview"])
        self._build_help_page(self.pages["help"])

        log_area = ttk.Frame(right, padding=(22, 0, 22, 14))
        log_area.pack(fill="x")
        log_head = ttk.Frame(log_area)
        log_head.pack(fill="x", pady=(0, 4))
        ttk.Label(log_head, text="Журнал", font=("Segoe UI", 9, "bold")).pack(side="left")
        ttk.Button(log_head, text="Очистить", command=self._clear_log).pack(side="right")
        self.log = scrolledtext.ScrolledText(
            log_area,
            height=8,
            bg="#0f172a",
            fg="#e2e8f0",
            insertbackground="#e2e8f0",
            relief="flat",
            font=("Consolas", 9),
            state="disabled",
        )
        self.log.pack(fill="x")
        self.current_page = "overview"
        self._activate_page("overview")

    def _build_overview_page(self, page: ttk.Frame) -> None:
        self.native_status_var = tk.StringVar(value="Проверка службы…")
        home = ttk.LabelFrame(page, text="Главная", padding=14)
        home.pack(fill="x", pady=(0, 12))
        ttk.Label(home, textvariable=self.target_var, font=("Segoe UI", 13, "bold")).pack(anchor="w")
        self.active_mode_var = tk.StringVar(value="")
        ttk.Label(home, textvariable=self.active_mode_var, font=("Segoe UI", 9, "bold"), foreground="#1d4ed8").pack(anchor="w", pady=(2, 0))
        self.home_status = ttk.Label(home, textvariable=self.target_status_var, font=("Segoe UI", 10, "bold"))
        self.home_status.pack(anchor="w", pady=(4, 0))
        home_row = ttk.Frame(home)
        home_row.pack(fill="x", pady=(12, 0))
        self.home_primary = ttk.Button(home_row, text="Установить / запустить", style="Accent.TButton", command=self._home_primary)
        self.home_primary.pack(side="left", padx=(0, 8))
        ToolTip(self.home_primary, "Одна основная кнопка: установить, запустить или остановить текущий режим.")
        self.buttons.append(self.home_primary)
        self.home_upload = ttk.Button(home_row, text="Открыть PS5Upload", command=self._open_ui)
        self.home_upload.pack(side="left", padx=(0, 8))
        ToolTip(self.home_upload, "Открыть PS5Upload на порту 19113.")
        self.buttons.append(self.home_upload)
        self.home_autoloader = ttk.Button(home_row, text="Установить ElNino на PS5", command=self._send_autoloader)
        self.home_autoloader.pack(side="left")
        ToolTip(self.home_autoloader, "Отправить ElNino Autoloader на PS5:9021. После установки перезагрузите PS5.")
        self.buttons.append(self.home_autoloader)
        self.progress = ttk.Progressbar(home_row, mode="indeterminate", length=80)
        self.progress.pack(side="right")
        self.advanced_open = True
        self.advanced_btn = ttk.Button(page, text="Дополнительно ▾", command=self._toggle_advanced)
        self.advanced_btn.pack(anchor="w", pady=(0, 8))
        self.advanced_remote = ttk.Frame(page)
        ttk.Button(self.advanced_remote, text="Установки", command=self._open_instances).pack(side="left", padx=(0, 8))
        ttk.Button(self.advanced_remote, text="+ Новый сервер", command=self._open_remote_dialog).pack(side="left")
        self.advanced_docker_actions = ttk.Frame(page)
        ttk.Button(self.advanced_docker_actions, text="Обновить сервис", command=self._update_service).pack(side="left", padx=(0, 8))
        ttk.Button(self.advanced_docker_actions, text="Удалить установку", style="Danger.TButton", command=self._uninstall).pack(side="left")
        actions = ttk.LabelFrame(page, text="Управление установкой", padding=12)
        self.overview_actions = actions
        action_row = ttk.Frame(actions)
        action_row.pack(fill="x")
        action_row2 = ttk.Frame(actions)
        action_row2.pack(fill="x", pady=(8, 0))
        def add_action(key: str, text: str, command, tip: str, style: str = "TButton", side: str = "left", parent: ttk.Frame | None = None) -> ttk.Button:
            b = ttk.Button(parent or action_row, text=text, command=command, style=style)
            b.pack(side=side, padx=(0, 8) if side == "left" else (8, 0))
            ToolTip(b, tip)
            self.action_buttons[key] = b
            self.buttons.append(b)
            return b
        add_action("install", "Установить / запустить", self._install, "Первый запуск: создать .env, собрать образ и запустить контейнеры.", "Accent.TButton")
        add_action("stop", "Остановить", self._stop, "Остановить контейнеры. Данные сохраняются.")
        add_action("open", "Открыть PS5Upload", self._open_ui, "Открыть веб-интерфейс PS5Upload (порт 19113).")
        add_action("update", "Обновить сервис", self._update_service, "Пересобрать образ и перезапустить сервис. Данные сохраняются.")
        add_action("autoloader", "Установить ElNino на PS5", self._send_autoloader, "Отправить ElNino Autoloader на PS5:9021.", parent=action_row2)
        add_action("guide", "Руководство", self._open_guide, "Открыть пошаговое руководство.", parent=action_row2)
        add_action("uninstall", "Удалить установку", self._uninstall, "Удалить контейнеры, volumes и .env. downloads/ и pkgs/ сохраняются.", "Danger.TButton", "right", action_row2)
        self.progress = ttk.Progressbar(action_row, mode="indeterminate", length=80)
        self.progress.pack(side="right", padx=(8, 0))

        self.docker_frame = ttk.LabelFrame(page, text="Docker", padding=12)
        docker_row = ttk.Frame(self.docker_frame)
        docker_row.pack(fill="x")
        self.status_lbl = ttk.Label(docker_row, textvariable=self.status_var, font=("Segoe UI", 10, "bold"))
        self.status_lbl.pack(side="left")
        self.docker_btn = ttk.Button(docker_row, text="Проверить Docker", command=self._check_docker)
        self.docker_btn.pack(side="right")
        ToolTip(self.docker_btn, "Проверить Docker и Compose на текущей цели.")
        self.buttons.append(self.docker_btn)
        docker_text = "Установить Docker Desktop" if os.name == "nt" else "Установить Docker"
        self.docker_install_btn = ttk.Button(docker_row, text=docker_text, command=self._install_docker)
        self.docker_install_btn.pack(side="right", padx=(0, 8))
        ToolTip(self.docker_install_btn, "Установить Docker Desktop (Windows) или Docker Engine и Compose (Linux).")
        self.buttons.append(self.docker_install_btn)

        config = ttk.LabelFrame(page, text="Параметры сети", padding=12)
        self.overview_network = config
        ttk.Label(config, textvariable=self.config_context_var, font=("Segoe UI", 8, "bold")).grid(row=0, column=0, columnspan=4, sticky="w", pady=(0, 4))
        ttk.Label(config, text="DNS для PS5 (определяется автоматически):").grid(row=1, column=0, sticky="w", padx=(0, 12), pady=6)
        ttk.Entry(config, textvariable=self.server_var, width=24, state="readonly").grid(row=1, column=1, sticky="w", pady=6)
        ttk.Label(config, text="IP PlayStation 5:").grid(row=2, column=0, sticky="w", padx=(0, 12), pady=6)
        ttk.Entry(config, textvariable=self.ps5_var, width=24).grid(row=2, column=1, sticky="w", pady=6)
        check_btn = ttk.Button(config, text="Проверить порты", command=self._check_ps5)
        check_btn.grid(row=2, column=2, sticky="w", padx=(10, 0), pady=6)
        ToolTip(check_btn, "Проверить порты 8084/9021 на PS5.")
        config.columnconfigure(3, weight=1)

        native = ttk.LabelFrame(page, text=f"Без Docker — {native_service_name()}", padding=12)
        self.overview_native = native
        native_left = ttk.Frame(native)
        native_left.pack(side="left", fill="x", expand=True)
        ttk.Label(native_left, textvariable=self.native_status_var, font=("Segoe UI", 10, "bold")).pack(anchor="w")
        ttk.Label(native_left, text=f"LAN-IP этого ПК для DNS PS5: {local_ipv4() or 'не определён'}", font=("Segoe UI", 9)).pack(anchor="w", pady=(2, 0))
        native_ip = ttk.Frame(native_left)
        native_ip.pack(anchor="w", pady=(6, 0))
        ttk.Label(native_ip, text="IP PlayStation 5:").pack(side="left", padx=(0, 8))
        ttk.Entry(native_ip, textvariable=self.ps5_var, width=20).pack(side="left")
        self.b_native_uninstall = ttk.Button(native, text="Удалить службу", command=self._uninstall_native_service)
        ToolTip(self.b_native_uninstall, "Остановить и удалить службу, правила firewall и сертификат. downloads/, pkgs/ и native-data/ сохраняются.")
        self.buttons.append(self.b_native_uninstall)
        self.b_native_stop = ttk.Button(native, text="Остановить", command=self._stop_native_service)
        ToolTip(self.b_native_stop, "Остановить службу и вернуть ICS в состояние до установки; служба останется установленной.")
        self.buttons.append(self.b_native_stop)
        self.b_native_install = ttk.Button(native, text="Установить службу", style="Accent.TButton", command=self._install_native_service)
        self.b_native_install.pack(side="right", padx=(0, 8))
        ToolTip(self.b_native_install, "Офлайн-установка службы Windows: локальный DNS, HTTP/HTTPS, watcher и PS5Upload. Потребуется UAC. Если порт 53 занят ICS, установщик спросит разрешение на его остановку.")
        self.buttons.append(self.b_native_install)


    def _build_help_page(self, page: ttk.Frame) -> None:
        help_file = self.project / "docs" / "help.html"
        if HtmlFrame is None or not help_file.is_file():
            ttk.Label(page, text="Быстрый старт", font=("Segoe UI", 14, "bold")).pack(anchor="w", pady=(0, 8))
            hint = (
                "1. На PS5: Настройки → Сеть → DNS вручную = IP компьютера/сервера.\n"
                "2. На PS5: Настройки → Руководство пользователя → должна открыться ElNino.\n"
                "3. При ошибке P12FD_ENTRY_MISS перезагрузите PS5 и повторите.\n"
                "4. После цепочки нажмите «Установить ElNino на PS5» и перезагрузите PS5.\n"
                "5. В обычной работе: ElNino → подождать 10–20 секунд → PS5Upload."
            )
            ttk.Label(page, text=hint, wraplength=760, justify="left", font=("Segoe UI", 10)).pack(anchor="w")
            ttk.Label(page, text="HTML-справка недоступна: установите tkinterweb или откройте docs/help.html.", wraplength=760, justify="left", font=("Segoe UI", 9)).pack(anchor="w", pady=(16, 0))
            tk.Label(page, text="PS5 14.00–14.42. Прошивку не обновлять. В PSN не выходить.", bg="#f4f6fb", fg="#b45309", font=("Segoe UI", 9)).pack(anchor="w", pady=(18, 0))
            return
        self._help_html = help_file.read_text(encoding="utf-8")
        self._help_base_url = help_file.parent.as_uri() + "/"
        body = ttk.Frame(page)
        body.pack(fill="both", expand=True)
        nav = tk.Frame(body, bg="#eef2f7", width=190)
        nav.pack(side="left", fill="y", padx=(0, 12))
        nav.pack_propagate(False)
        self.help_nav_buttons: dict[str, tk.Button] = {}
        sections = (
            ("quickstart", "Быстрый старт"),
            ("modes", "Режимы"),
            ("docker", "Docker"),
            ("native", "Служба"),
            ("ps5", "PS5"),
            ("ps5upload", "PS5Upload"),
            ("pm", "Payload Manager"),
            ("updates", "Обновления"),
            ("problems", "Проблемы"),
        )
        for key, label in sections:
            b = tk.Button(
                nav, text=label, anchor="w", padx=12, pady=8, relief="flat", bd=0,
                bg="#eef2f7", fg="#0f172a", activebackground="#dbeafe", activeforeground="#1d4ed8",
                font=("Segoe UI", 9), cursor="hand2", command=lambda k=key: self._show_help_section(k),
            )
            b.pack(fill="x", pady=1)
            self.help_nav_buttons[key] = b
        viewer = ttk.Frame(body)
        viewer.pack(side="left", fill="both", expand=True)
        self.help_html_frame = HtmlFrame(viewer, messages_enabled=False, height=560)
        self.help_html_frame.pack(fill="both", expand=True)
        bottom = ttk.Frame(page)
        bottom.pack(fill="x", pady=(10, 0))
        tk.Label(bottom, text="PS5 14.00–14.42. Прошивку не обновлять. В PSN не выходить.", bg="#f4f6fb", fg="#b45309", font=("Segoe UI", 9)).pack(side="right")
        self._show_help_section("quickstart")

    def _show_help_section(self, key: str) -> None:
        if not getattr(self, "_help_html", ""):
            return
        try:
            self.help_html_frame.load_html(self._help_html, base_url=self._help_base_url, fragment=key)
        except Exception as exc:  # noqa: BLE001
            self._log(f"Справка: {exc}")
            return
        for section, button in self.help_nav_buttons.items():
            active = section == key
            button.configure(bg="#2563eb" if active else "#eef2f7", fg="white" if active else "#0f172a")

    def _native_service_state(self) -> str:
        if os.name != "nt":
            if not Path("/etc/systemd/system/ps5jailbreak.service").is_file():
                return "missing"
            try:
                r = subprocess.run(["systemctl", "is-active", "ps5jailbreak.service"], capture_output=True, text=True, timeout=10)
                return "running" if (r.stdout or "").strip() == "active" else "stopped"
            except Exception:  # noqa: BLE001
                return "stopped"
        script = (
            "try { $s = Get-Service -Name 'PS5JailbreakService' -ErrorAction Stop; "
            "if ($s.Status -eq 'Running') { 'running' } else { 'stopped' } } catch { 'missing' }"
        )
        try:
            r = subprocess.run(
                ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", script],
                capture_output=True, text=True, timeout=15,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            value = (r.stdout or "").strip().lower()
            if "running" in value:
                return "running"
            if "stopped" in value:
                return "stopped"
            return "missing"
        except Exception:  # noqa: BLE001
            return "missing"

    def _refresh_native_status(self) -> None:
        if not hasattr(self, "native_status_var"):
            return
        state = self._native_service_state()
        self.native_status_var.set(
            {
                "running": "Служба работает",
                "stopped": "Служба остановлена",
                "missing": "Служба не установлена",
            }.get(state, "Служба не установлена")
        )
        self._update_native_buttons(state)
        self._update_target_ui()
        self._update_home_primary()

    def _update_native_buttons(self, state: str) -> None:
        for button in (self.b_native_install, self.b_native_stop, self.b_native_uninstall):
            button.pack_forget()
        if state == "missing":
            self.b_native_install.configure(text="Установить службу")
            self.b_native_install.pack(side="right", padx=(0, 8))
        elif state == "stopped":
            self.b_native_install.configure(text="Запустить службу")
            self.b_native_uninstall.pack(side="right")
            self.b_native_install.pack(side="right", padx=(0, 8))
        else:
            self.b_native_install.configure(text="Переустановить")
            self.b_native_uninstall.pack(side="right")
            self.b_native_stop.pack(side="right", padx=(0, 8))
            self.b_native_install.pack(side="right", padx=(0, 8))

    def _write_native_config(self, server: str, ps5: str) -> None:
        env = read_env(self.project / ".env")
        data = {
            "server_ip": server,
            "ps5_ip": ps5,
            "upstream_dns_1": env.get("UPSTREAM_DNS_1", "1.1.1.1"),
            "upstream_dns_2": env.get("UPSTREAM_DNS_2", "8.8.8.8"),
        }
        path = self.project / "native" / "native-config.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    def _local_ports_busy(self) -> list[int]:
        busy: list[int] = []
        for port in (80, 443, 19113):
            try:
                with socket.create_connection(("127.0.0.1", port), timeout=0.35):
                    busy.append(port)
            except OSError:
                pass
        return busy

    def _native_udp53_owner(self) -> str:
        if os.name != "nt":
            return ""
        ps = (
            "try { $u = Get-NetUDPEndpoint -LocalPort 53 -ErrorAction SilentlyContinue | "
            "Where-Object { $_.LocalAddress -eq '0.0.0.0' } | Select-Object -First 1; "
            "if (-not $u) { '' } else { $s = Get-CimInstance Win32_Service -Filter "
            "\"ProcessId=$($u.OwningProcess)\" -ErrorAction SilentlyContinue; "
            "if ($s) { $s.Name } else { 'PID ' + $u.OwningProcess } } } catch { '' }"
        )
        try:
            r = subprocess.run(
                ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", ps],
                capture_output=True, text=True, timeout=15,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            return (r.stdout or "").strip()
        except Exception:  # noqa: BLE001
            return ""

    def _run_native_elevated(self, script_name: str, extra_args: tuple[str, ...] = ()) -> tuple[int, str]:
        script_path = (self.project / "native" / script_name).resolve()
        if os.name != "nt":
            if os.geteuid() == 0:
                cmd = ["bash", str(script_path)]
            elif shutil.which("pkexec"):
                cmd = ["pkexec", "bash", str(script_path)]
            else:
                return 1, "pkexec не найден: запустите скрипт от root вручную."
            r = subprocess.run(cmd, capture_output=True, text=True, timeout=300)
            return r.returncode, (r.stdout or "") + (r.stderr or "")
        script = str(script_path).replace("'", "''")
        extra = "".join(f",'{a}'" for a in extra_args)
        ps = (
            "$p = Start-Process -FilePath 'powershell.exe' -Verb RunAs -Wait -PassThru "
            f"-ArgumentList @('-NoProfile','-ExecutionPolicy','Bypass','-File','{script}'{extra}); "
            "exit $p.ExitCode"
        )
        r = subprocess.run(
            ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", ps],
            capture_output=True, text=True, timeout=300,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        return r.returncode, (r.stdout or "") + (r.stderr or "")

    def _install_native_service(self) -> None:
        if os.name != "nt" and not sys.platform.startswith("linux"):
            messagebox.showinfo(native_service_name(), "Native-режим поддерживается только Windows и Linux.")
            return
        label = native_service_name()
        server = local_ipv4()
        ps5 = self.ps5_var.get().strip()
        if not valid_ipv4(server) or not valid_ipv4(ps5):
            messagebox.showerror(label, "Не удалось определить LAN-IP этого ПК или введён неверный IP PS5.")
            return
        service_file = self.project / "native" / ("PS5JailbreakService.exe" if os.name == "nt" else "ps5_native_service.py")
        if not service_file.is_file():
            messagebox.showerror(label, "В этой сборке нет native-службы.")
            return
        busy = self._local_ports_busy()
        if busy:
            messagebox.showerror(
                label,
                "Порты " + ", ".join(str(p) for p in busy) + " уже заняты на этом ПК — вероятно, локальным Docker или другой программой. "
                "Остановите локальный Docker-сервер и повторите установку.",
            )
            return
        owner = self._native_udp53_owner() if os.name == "nt" else ""
        stop_ics = False
        if owner == "SharedAccess":
            if not messagebox.askyesno(
                "Порт 53 занят ICS",
                "Порт 53 занят службой Windows ICS (SharedAccess) — обычно она используется Hyper-V Default Switch, WSL или точкой доступа.\n\n"
                "Native-службе нужен порт 53. Остановить ICS на время работы службы?\n"
                "Исходное состояние будет сохранено и восстановлено при остановке или удалении службы.",
                parent=self.window,
            ):
                return
            stop_ics = True
        elif owner:
            messagebox.showerror(
                "Порт 53 занят",
                f"Порт 53 занят: {owner}. Освободите его и повторите установку.",
            )
            return
        self._write_native_config(server, ps5)
        self.store.update("local", server_ip=server, ps5_ip=ps5)
        for rel in ("native-data/state/web-shared.json", "native-data/ava/consoles", "native-data/ava/peers"):
            try:
                (self.project / rel).unlink(missing_ok=True)
            except OSError:
                pass

        def task() -> None:
            script = "install-service.ps1" if os.name == "nt" else "install-service.sh"
            rc, out = self._run_native_elevated(script, ("-StopIcs",) if stop_ics else ())
            for line in out.splitlines():
                if line.strip():
                    self._log(line.strip())
            if rc != 0:
                raise RuntimeError(f"Установка службы не удалась (код {rc}).")
            self._log(f"{label} установлена. Локальный DNS: " + server)

        self._start_task(f"Установка: {label}", task)

    def _stop_native_service(self) -> None:
        if os.name != "nt" and not sys.platform.startswith("linux"):
            return
        label = native_service_name()

        def task() -> None:
            script = "stop-service.ps1" if os.name == "nt" else "stop-service.sh"
            rc, out = self._run_native_elevated(script)
            for line in out.splitlines():
                if line.strip():
                    self._log(line.strip())
            if rc != 0:
                raise RuntimeError(f"Остановка службы не удалась (код {rc}).")
            if os.name == "nt":
                self._log("Служба остановлена; ICS возвращён в состояние до установки.")

        self._start_task(f"Остановка: {label}", task)

    def _uninstall_native_service(self) -> None:
        if os.name != "nt" and not sys.platform.startswith("linux"):
            return
        label = native_service_name()
        script = "uninstall-service.ps1" if os.name == "nt" else "uninstall-service.sh"
        if not (self.project / "native" / script).is_file():
            messagebox.showerror(label, "Скрипт удаления не найден.")
            return

        def task() -> None:
            rc, out = self._run_native_elevated(script)
            for line in out.splitlines():
                if line.strip():
                    self._log(line.strip())
            if rc != 0:
                raise RuntimeError(f"Удаление службы не удалось (код {rc}).")
            self._log(f"{label} удалена; downloads/, pkgs/ и native-data/ сохранены.")

        self._start_task(f"Удаление: {label}", task)

    def _clear_log(self) -> None:
        self.log.configure(state="normal")
        self.log.delete("1.0", "end")
        self.log.configure(state="disabled")

    def _activate_page(self, page: str) -> None:
        for key, frame in self.pages.items():
            if key == page:
                frame.pack(fill="both", expand=True)
            else:
                frame.pack_forget()
        self.current_page = page
        for key, button in self.nav_buttons.items():
            button.configure(bg="#1e293b" if key == page else "#0f172a", fg="white" if key == page else "#cbd5e1")

    def _show_page(self, page: str) -> None:
        if page == "updates":
            self._show_updates()
        elif page == "instances":
            self._show_instances()
        else:
            self._activate_page(page)

    def _show_overview(self) -> None:
        self._activate_page("overview")

    def _show_updates(self) -> None:
        if self.install_mode == "docker" and self.remote_cfg and not self._ensure_remote_credentials():
            return
        self._activate_page("updates")
        panel = getattr(self, "updates_panel", None)
        if panel is None:
            panel = ComponentsPanel(self.pages["updates"], self)
            panel.pack(fill="both", expand=True)
            self.updates_panel = panel

    def _show_instances(self) -> None:
        self._activate_page("instances")
        panel = getattr(self, "instances_panel", None)
        if panel is None:
            panel = InstancesPanel(self.pages["instances"], self)
            panel.pack(fill="both", expand=True)
            self.instances_panel = panel
        else:
            panel._reload()

    def _build_ui(self) -> None:
        style = ttk.Style(self.window)
        try:
            style.theme_use("clam")
        except tk.TclError:
            pass
        style.configure("TFrame", background="#f4f6fb")
        style.configure("TLabel", background="#f4f6fb", foreground="#0f172a")
        style.configure("TLabelframe", background="#f4f6fb")
        style.configure("TLabelframe.Label", background="#f4f6fb", font=("Segoe UI", 10, "bold"))
        style.configure("TButton", padding=(10, 6), font=("Segoe UI", 9))
        style.configure("Accent.TButton", font=("Segoe UI", 10, "bold"))
        style.configure("Danger.TButton", foreground="#b91c1c", font=("Segoe UI", 9, "bold"))

        header = tk.Frame(self.window, bg="#0f172a", height=132)
        header.pack(fill="x")
        header.pack_propagate(False)
        tk.Label(
            header,
            text="PS5 Jailbreak",
            bg="#0f172a",
            fg="white",
            font=("Segoe UI", 24, "bold"),
        ).pack(anchor="w", padx=28, pady=(16, 2))
        tk.Label(
            header,
            text="ElNino + kstuff + ShadowMountPlus + PS5Upload — Docker-установщик",
            bg="#0f172a",
            fg="#c7d2fe",
            font=("Segoe UI", 11),
        ).pack(anchor="w", padx=28)
        tk.Label(
            header,
            text="Для PS5 14.00–14.42. Прошивку не обновлять. В PSN не выходить.",
            bg="#0f172a",
            fg="#fca5a5",
            font=("Segoe UI", 9),
        ).pack(anchor="w", padx=28, pady=(4, 0))

        body = ttk.Frame(self.window, padding=(24, 18, 24, 14))
        body.pack(fill="both", expand=True)

        target_frame = ttk.LabelFrame(body, text="Текущая установка", padding=10)
        target_frame.pack(fill="x", pady=(0, 12))
        target_left = ttk.Frame(target_frame)
        target_left.pack(side="left", fill="x", expand=True)
        ttk.Label(target_left, textvariable=self.target_var, font=("Segoe UI", 11, "bold")).pack(anchor="w")
        self.target_status_lbl = ttk.Label(target_left, textvariable=self.target_status_var, font=("Segoe UI", 9))
        self.target_status_lbl.pack(anchor="w", pady=(2, 0))
        btn_new = ttk.Button(target_frame, text="Новый сервер…", command=self._open_remote_dialog)
        btn_new.pack(side="right", padx=(8, 0))
        ToolTip(btn_new, "Добавить удалённый Docker-сервер по SSH и выбрать его для новой установки.")
        self.buttons.append(btn_new)
        btn_instances = ttk.Button(target_frame, text="Установки", command=self._open_instances)
        btn_instances.pack(side="right")
        ToolTip(btn_instances, "Открыть список всех установок: локальный ПК и удалённые серверы. Там можно переключить текущую цель.")
        self.buttons.append(btn_instances)

        # Docker status
        docker_frame = ttk.LabelFrame(body, text="1. Docker на этом компьютере", padding=12)
        docker_frame.pack(fill="x", pady=(0, 12))
        self.docker_frame = docker_frame
        docker_top = ttk.Frame(docker_frame)
        docker_top.pack(fill="x")
        self.status_lbl = ttk.Label(docker_top, textvariable=self.status_var, font=("Segoe UI", 10, "bold"))
        self.status_lbl.pack(side="left")
        self.docker_btn = ttk.Button(docker_top, text="Проверить Docker", command=self._check_docker)
        self.docker_btn.pack(side="right")
        ToolTip(self.docker_btn, "Проверить, запущен ли Docker и Docker Compose на текущей цели (локально или по SSH).")
        self.buttons.append(self.docker_btn)
        docker_text = "Установить Docker Desktop" if os.name == "nt" else "Установить Docker"
        self.docker_install_btn = ttk.Button(docker_top, text=docker_text, command=self._install_docker)
        self.docker_install_btn.pack(side="right", padx=(0, 8))
        ToolTip(self.docker_install_btn, "Установить Docker Desktop на этом ПК (Windows) или Docker Engine и Compose (Linux).")
        self.buttons.append(self.docker_install_btn)

        # Settings
        config = ttk.LabelFrame(body, text="2. Параметры сети", padding=12)
        config.pack(fill="x", pady=(0, 12))
        ttk.Label(config, textvariable=self.config_context_var, font=("Segoe UI", 8, "bold")).grid(
            row=0, column=0, columnspan=4, sticky="w", pady=(0, 4)
        )

        row = 1
        ttk.Label(config, text="IP этого компьютера / сервера (DNS для PS5):").grid(row=row, column=0, sticky="w", padx=(0, 12), pady=6)
        ttk.Entry(config, textvariable=self.server_var, width=24).grid(row=row, column=1, sticky="w", pady=6)
        detect_btn = ttk.Button(config, text="Определить", command=self._detect_ip)
        detect_btn.grid(row=row, column=2, sticky="w", padx=(10, 0), pady=6)
        ToolTip(detect_btn, "Подставить LAN-IP этого компьютера. Для удалённого сервера укажите LAN-IP сервера вручную.")
        row += 1
        ttk.Label(config, text="IP PlayStation 5:").grid(row=row, column=0, sticky="w", padx=(0, 12), pady=6)
        ttk.Entry(config, textvariable=self.ps5_var, width=24).grid(row=row, column=1, sticky="w", pady=6)
        check_btn = ttk.Button(config, text="Проверить порт 8084", command=self._check_ps5)
        check_btn.grid(row=row, column=2, sticky="w", padx=(10, 0), pady=6)
        ToolTip(check_btn, "Проверить, отвечает ли PS5 на портах 8084/9021. Для этого ElNino уже должен быть запущен на консоли.")
        config.columnconfigure(3, weight=1)

        # Actions
        actions = ttk.LabelFrame(body, text="3. Установка и управление", padding=12)
        actions.pack(fill="x", pady=(0, 12))
        actions_row1 = ttk.Frame(actions)
        actions_row1.pack(fill="x", pady=(0, 7))
        actions_row2 = ttk.Frame(actions)
        actions_row2.pack(fill="x")
        b_install = ttk.Button(actions_row1, text="Установить / запустить", style="Accent.TButton", command=self._install)
        b_install.pack(side="left", padx=(0, 8))
        ToolTip(b_install, "Первый запуск: создать .env, собрать образ и запустить оба контейнера на текущей цели.")
        self.buttons.append(b_install)
        self.action_buttons["install"] = b_install
        for key, text, command, tip in (
            ("stop", "Остановить", self._stop, "Остановить контейнеры. Настройки, сертификат, данные PS5Upload и файлы сохраняются."),
            ("open", "Открыть PS5Upload", self._open_ui, "Открыть веб-интерфейс PS5Upload на текущем сервере (порт 19113)."),
            ("update", "Обновить сервис", self._update_service, "Пересобрать образ и перезапустить сервис. Не удаляет .env, volumes, downloads, pkgs и выбранные компоненты. Также запускает остановленный сервис."),
        ):
            b = ttk.Button(actions_row1, text=text, command=command)
            b.pack(side="left", padx=(0, 8))
            ToolTip(b, tip)
            self.action_buttons[key] = b
            self.buttons.append(b)
        self.progress = ttk.Progressbar(actions_row1, mode="indeterminate", length=80)
        self.progress.pack(side="right", padx=(8, 0))
        for key, text, command, tip in (
            ("autoloader", "Установить ElNino на PS5", self._send_autoloader, "Отправить ElNino Autoloader на PS5:9021. Нужен запущенный ElNino на консоли; после установки перезагрузите PS5."),
            ("guide", "Открыть руководство", self._open_guide, "Открыть локальный PDF-файл с пошаговым руководством."),
            ("logs", "Журнал", self._show_logs, "Показать журнал операций и ошибок."),
            ("components", "Компоненты и версии", self._open_components, "Проверить новые версии ElNino, kstuff, ShadowMountPlus и PS5Upload; выбрать любую версию; переключить PR #54."),
        ):
            b = ttk.Button(actions_row2, text=text, command=command)
            b.pack(side="left", padx=(0, 8))
            ToolTip(b, tip)
            self.action_buttons[key] = b
            self.buttons.append(b)
        b_uninstall = ttk.Button(
            actions_row2,
            text="Удалить установку",
            style="Danger.TButton",
            command=self._uninstall,
        )
        b_uninstall.pack(side="right")
        ToolTip(b_uninstall, "Удалить контейнеры, volumes, образ и .env на текущей цели. downloads/ и pkgs/ сохраняются. На PS5 приложение и DNS убираются вручную.")
        self.action_buttons["uninstall"] = b_uninstall
        self.buttons.append(b_uninstall)
        ttk.Label(
            actions,
            text="Подсказка: кнопки меняются по состоянию, а при наведении на кнопку появляется помощь. До установки — «Установить / запустить». После — «Обновить сервис» / «Запустить / обновить» и «Удалить установку». Версии — «Компоненты и версии».",
            wraplength=770,
            font=("Segoe UI", 8),
        ).pack(anchor="w", pady=(8, 0))

        # Instructions
        hints = ttk.LabelFrame(body, text="4. Что делать на PS5", padding=12)
        hints.pack(fill="x", pady=(0, 10))
        hint = (
            "1. На PS5: Настройки → Сеть → DNS вручную = IP компьютера (поле выше). Тест PSN может ругаться — это нормально.\n"
            "2. На PS5: Настройки → Руководство пользователя — должна открыться ElNino. Первый запуск может упасть с P12FD_ENTRY_MISS: перезагрузите PS5 и повторите.\n"
            "3. После успешной цепочки нажмите «Установить ElNino на PS5», перезагрузите PS5 и запустите приложение «ElNino eymenhuda's Fork».\n"
            "4. В обычной работе после включения PS5: запустить ElNino → подождать 10–20 секунд → открыть PS5Upload."
        )
        ttk.Label(hints, text=hint, wraplength=770, justify="left").pack(anchor="w")

        # Log
        ttk.Label(body, text="Журнал:").pack(anchor="w", pady=(2, 4))
        self.log = scrolledtext.ScrolledText(
            body,
            height=8,
            bg="#0f172a",
            fg="#e2e8f0",
            insertbackground="#e2e8f0",
            relief="flat",
            font=("Consolas", 9),
            state="disabled",
        )
        self.log.pack(fill="both", expand=True)

    # ---------- Log / queue ----------
    def _log(self, text: str) -> None:
        self.q.put(("log", text))

    def append_log(self, text: str) -> None:
        self.log.configure(state="normal")
        self.log.insert("end", text + "\n")
        self.log.see("end")
        self.log.configure(state="disabled")

    def _drain_queue(self) -> None:
        try:
            while True:
                kind, value = self.q.get_nowait()
                if kind == "log":
                    self.append_log(str(value))
                elif kind == "done":
                    self._finish_task()
                elif kind == "docker":
                    self._apply_docker_state(bool(value[0]), str(value[1]))
                elif kind == "target":
                    self._update_target_ui()
                elif kind == "relaunch":
                    self._relaunch_with_docker_group()
        except queue.Empty:
            pass
        self.window.after(120, self._drain_queue)

    def _set_buttons(self, enabled: bool) -> None:
        state = "normal" if enabled else "disabled"
        for b in self.buttons:
            try:
                b.configure(state=state)
            except tk.TclError:
                pass

    def _start_task(self, title: str, func) -> None:
        if self.busy:
            return
        self.busy = True
        self._set_buttons(False)
        if self.progress:
            self.progress.start(10)
        self.append_log(f"\n=== {title} ===")

        def worker() -> None:
            try:
                func()
            except Exception as exc:  # noqa: BLE001
                self.q.put(("log", f"ОШИБКА: {exc}"))
            finally:
                self.q.put(("done", None))

        threading.Thread(target=worker, daemon=True).start()

    def _finish_task(self) -> None:
        self.busy = False
        if self.progress:
            self.progress.stop()
        self._set_buttons(True)
        self._refresh_native_status()

    def _run_streaming(self, args: list[str], env: dict[str, str] | None = None) -> None:
        self._log("$ " + " ".join(str(x) for x in args))
        kwargs: dict = {}
        if os.name == "nt":
            kwargs["creationflags"] = subprocess.CREATE_NO_WINDOW
        if env is not None:
            kwargs["env"] = env
        p = subprocess.Popen(
            args,
            cwd=str(self.project),
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
            **kwargs,
        )
        assert p.stdout is not None
        for line in p.stdout:
            self._log(line.rstrip())
        rc = p.wait()
        if rc != 0:
            raise RuntimeError(f"команда завершилась с кодом {rc}")

    # ---------- Docker / network helpers ----------
    def _check_docker(self) -> None:
        if self.remote_cfg:
            if not self._ensure_remote_credentials():
                return
            proceed, need_install = self._remote_install_preflight()
            if not proceed:
                return
            if need_install:
                def task() -> None:
                    backend = RemoteBackend(self.remote_cfg)
                    try:
                        backend.connect()
                        ok, msg = backend.install_docker()
                        if ok:
                            ok, msg = backend.docker_ready()
                        self.q.put(("docker", (ok, msg)))
                        self._log(msg)
                    finally:
                        backend.close()

                self._start_task("Установка Docker на сервере", task)
                return
        self._refresh_docker()

    def _refresh_docker(self) -> None:
        if self.remote_cfg and not (self.remote_cfg.password or self.remote_cfg.key_path):
            self._apply_docker_state(False, "Удалённый сервер — нужен SSH-пароль")
            self._log("Для проверки удалённого Docker введите SSH-пароль.")
            return
        self.status_var.set("Проверка Docker…")
        if self.status_lbl:
            self.status_lbl.configure(foreground="#0f172a")

        def task() -> None:
            if self.remote_cfg:
                backend = RemoteBackend(self.remote_cfg)
                try:
                    backend.connect()
                    ok, msg = backend.docker_ready()
                except Exception as exc:  # noqa: BLE001
                    ok, msg = False, f"Удалённый сервер: {exc}"
                finally:
                    backend.close()
                self.q.put(("docker", (ok, msg)))
                self._log(msg)
                return
            ok, msg = docker_ready()
            self.q.put(("docker", (ok, msg)))
            # Verify compose only when Docker daemon is up.
            if ok:
                pref, label = compose_prefix()
                self.compose_cmd = pref
                self._log(f"Compose: {label}")
            else:
                self._log(msg)

        self._start_task("Проверка Docker", task)

    def _update_docker_install_button(self) -> None:
        button = getattr(self, "docker_install_btn", None)
        if button is None:
            return
        show = (getattr(self, "install_mode", "docker") == "docker" and not self.remote_cfg and docker_exe() is None)
        if show:
            if not button.winfo_manager():
                button.pack(side="right", padx=(0, 8), before=self.docker_btn)
        else:
            button.pack_forget()

    def _apply_docker_state(self, ok: bool, msg: str) -> None:
        self.docker_ok = ok
        self.status_var.set(msg)
        if self.status_lbl:
            self.status_lbl.configure(foreground="#047857" if ok else "#b91c1c")
        self._update_docker_install_button()
        self._update_target_ui()

    def _detect_ip(self) -> None:
        if getattr(self, "install_mode", "docker") == "docker":
            inst = self.store.active()
            if inst.get("kind") == "remote":
                remote_ip = str(inst.get("server_ip") or inst.get("host") or "").strip()
                if valid_ipv4(remote_ip):
                    self.server_var.set(remote_ip)
                    return
        self.server_var.set(local_ipv4())

    def _has_docker_group(self) -> bool:
        if os.name == "nt" or grp is None:
            return True
        try:
            gid = grp.getgrnam("docker").gr_gid
        except KeyError:
            return False
        return gid in os.getgroups()

    def _relaunch_with_docker_group(self) -> None:
        if self._has_docker_group():
            return
        sg = shutil.which("sg")
        if not sg:
            self._log("Не удалось перезапустить установщик автоматически. Перезайдите в сеанс Mint.")
            self._apply_docker_state(False, "Docker установлен; перезайдите в сеанс")
            return
        save_install_mode("docker")
        command = (
            f"cd {shlex.quote(str(self.project))} && "
            f"{shlex.quote(sys.executable)} {shlex.quote(str(self.project / 'installer' / 'ps5_jailbreak_installer.py'))}"
        )
        try:
            proc = subprocess.Popen([sg, "docker", "-c", command], cwd=str(self.project), start_new_session=True)
            time.sleep(0.9)
            if proc.poll() is not None:
                self._log("Автоперезапуск не сработал. Перезайдите в сеанс Mint.")
                self._apply_docker_state(False, "Docker установлен; перезайдите в сеанс")
                return
            self._log("Установщик перезапущен с группой docker.")
            self.window.after(250, self.window.destroy)
        except Exception as exc:  # noqa: BLE001
            self._log(f"Автоперезапуск не сработал: {exc}")
            self._apply_docker_state(False, "Docker установлен; перезайдите в сеанс")

    def _install_docker(self) -> None:
        if os.name != "nt":
            if not messagebox.askyesno(
                "Docker на Linux",
                "Установить Docker Engine и Compose v2 локально?\n\nПотребуются права root (pkexec/sudo). "
                "Будут установлены пакеты Docker, служба запущена, пользователь добавлен в группу docker.",
                parent=self.window,
            ):
                return
            if os.geteuid() != 0 and not shutil.which("pkexec"):
                messagebox.showerror("Docker на Linux", "pkexec не найден. Запустите установщик от root или установите Docker вручную.")
                return
            user = getpass.getuser()
            script = f"""
set -e
if command -v apt-get >/dev/null 2>&1; then
  apt-get update
  if ! apt-get install -y docker.io docker-compose-v2; then
    apt-get install -y docker.io docker-compose
  fi
elif command -v dnf >/dev/null 2>&1; then
  dnf install -y docker docker-compose-plugin
elif command -v pacman >/dev/null 2>&1; then
  pacman -S --noconfirm docker docker-compose
else
  echo 'Не найден поддерживаемый пакетный менеджер (apt/dnf/pacman).' >&2
  exit 1
fi
systemctl enable --now docker
usermod -aG docker "{user}"
"""
            def task() -> None:
                cmd = ["sh", "-c", script] if os.geteuid() == 0 else ["pkexec", "sh", "-c", script]
                r = subprocess.run(cmd, capture_output=True, text=True, timeout=600)
                for line in ((r.stdout or "") + (r.stderr or "")).splitlines():
                    if line.strip():
                        self._log(line.strip())
                if r.returncode != 0:
                    raise RuntimeError(f"Установка Docker не удалась (код {r.returncode}).")
                self._log("Docker Engine и Compose установлены.")
                if not self._has_docker_group():
                    self._log("Перезапускаю установщик с группой docker…")
                    self.q.put(("relaunch", None))
                else:
                    self._log("Docker готов. Нажмите «Проверить Docker».")
                    self.q.put(("docker", (True, "Docker установлен")))
            self._start_task("Установка Docker", task)
            return
        winget = shutil.which("winget")
        if not winget:
            messagebox.showinfo(
                "Docker Desktop",
                "winget не найден. Установите Docker Desktop с сайта docker.com и запустите его.",
            )
            return
        if not messagebox.askyesno(
            "Docker Desktop",
            "Установить Docker Desktop через winget?\n\nПотребуется подтверждение UAC; после установки может понадобиться перезагрузка.",
        ):
            return
        ps = (
            f"Start-Process -FilePath '{winget}' -ArgumentList "
            "'install -e --id Docker.DockerDesktop --accept-package-agreements --accept-source-agreements' "
            "-Verb RunAs -Wait"
        )

        def task() -> None:
            self._run_streaming(["powershell", "-NoProfile", "-Command", ps])
            self._log("Docker Desktop установлен (или установщик завершился).")
            self._log("Запустите Docker Desktop, при необходимости перезагрузите Windows, затем нажмите «Проверить Docker».")

        self._start_task("Установка Docker Desktop", task)

    def _check_ps5(self) -> None:
        ip = self.ps5_var.get().strip()
        if not valid_ipv4(ip):
            messagebox.showerror("Ошибка", "Введите корректный IPv4 PS5.")
            return

        def task() -> None:
            ok = False
            for port in (8084, 9021):
                try:
                    with socket.create_connection((ip, port), timeout=2):
                        self._log(f"Порт {ip}:{port} открыт")
                        ok = True
                except OSError:
                    self._log(f"Порт {ip}:{port} закрыт")
            if not ok:
                self._log("PS5 пока не отвечает на 8084/9021. Сначала запустите ElNino на PS5.")

        self._start_task("Проверка PS5", task)

    # ---------- Actions ----------
    def _install(self) -> None:
        server = self.server_var.get().strip()
        ps5 = self.ps5_var.get().strip()
        if not valid_ipv4(server):
            messagebox.showerror("Ошибка", "Введите корректный IPv4 компьютера/сервера.")
            return
        if not valid_ipv4(ps5):
            messagebox.showerror("Ошибка", "Введите корректный IPv4 PS5.")
            return
        if not self.remote_cfg and self._native_service_state() == "running":
            messagebox.showerror(
                "Конфликт сервисов",
                "На этом ПК уже работает native-служба. Остановите её (или удалите) перед запуском локального Docker — иначе порты 80/443/19113 будут заняты.",
            )
            return
        need_docker_install = False
        if self.remote_cfg:
            proceed, need_docker_install = self._remote_install_preflight()
            if not proceed:
                return

        def task() -> None:
            if self.remote_cfg:
                backend = RemoteBackend(self.remote_cfg)
                try:
                    self._log(f"SSH: {self.remote_cfg.user}@{self.remote_cfg.host}:{self.remote_cfg.port}")
                    backend.connect()
                    if need_docker_install:
                        self._log("Установка Docker Engine + Compose на сервере…")
                        ok, msg = backend.install_docker()
                        if not ok:
                            raise RuntimeError(msg)
                        self.q.put(("docker", (True, msg)))
                    ok, msg = backend.docker_ready()
                    self._log(msg)
                    if not ok:
                        raise RuntimeError(msg)
                    self._log("Проверка базового образа nginx:alpine…")
                    pull_ok, pull_msg = backend.ensure_base_image()
                    self._log(pull_msg)
                    if not pull_ok:
                        raise RuntimeError(f"Не удалось загрузить nginx:alpine: {pull_msg[-1200:]}")
                    self._log("Загрузка приложения на удалённый сервер…")
                    backend.upload_app(self.project)
                    backend.write_text(".env", build_env_text(self.project, server, ps5))
                    rc, out = backend.compose_up(build=True)
                    if rc != 0:
                        raise RuntimeError(f"docker compose завершился с кодом {rc}:\n{out[-1500:]}")
                    self._wait_http(f"http://{server}/healthz")
                finally:
                    backend.close()
            else:
                ok, msg = docker_ready()
                self._log(msg)
                if not ok:
                    raise RuntimeError("Docker Desktop/Engine не запущен. Установите и запустите Docker, затем нажмите «Проверить Docker».")
                pref, label = compose_prefix()
                if not pref:
                    raise RuntimeError("Не найден Docker Compose (нужен Docker Compose v2).")
                self._log(f"Compose: {label}")
                self._write_env(server, ps5)
                (self.project / "downloads").mkdir(exist_ok=True)
                (self.project / "pkgs").mkdir(exist_ok=True)
                self._run_streaming(pref + ["-p", "ps5-jailbreak", "-f", str(self.compose_file), "up", "-d", "--build"])
                self._wait_http("http://127.0.0.1/healthz")
            self._log("Стек запущен.")
            self.service_running = True
            self.service_state = "running"
            self.store.update(self.store.active_id(), server_ip=server, ps5_ip=ps5, installed=True)
            self.q.put(("target", None))
            try:
                webbrowser.open(f"http://{server}:19113")
            except Exception:  # noqa: BLE001
                pass
            self._log(f"PS5Upload: http://{server}:19113")
            self._log(f"DNS для PS5: {server}")
            try:
                shortcut = create_update_shortcut()
                if shortcut:
                    self._log(f"Ярлык управления обновлениями: {shortcut}")
            except Exception as exc:  # noqa: BLE001
                self._log(f"Не удалось создать ярлык на рабочем столе: {exc}")

        self._start_task("Установка и запуск", task)

    def _write_env(self, server: str, ps5: str) -> None:
        (self.project / ".env").write_text(build_env_text(self.project, server, ps5), encoding="utf-8")
        self._log("Записан .env")

    def _wait_http(self, url: str, timeout: int = 45) -> None:
        deadline = time.time() + timeout
        last = ""
        while time.time() < deadline:
            try:
                with urllib.request.urlopen(url, timeout=2) as resp:
                    if resp.status < 500:
                        return
            except Exception as exc:  # noqa: BLE001
                last = str(exc)
            time.sleep(1.5)
        raise RuntimeError(f"Сервис не ответил за {timeout} с: {last}")

    def _update_service(self) -> None:
        remote = self.remote_cfg
        if remote is None and not (self.project / ".env").is_file():
            messagebox.showerror("Обновление сервиса", "Сервис ещё не установлен: сначала нажмите «Установить / запустить».")
            return
        if remote is not None and not self._ensure_remote_credentials():
            return
        env = os.environ.copy()
        if remote is None:
            env.update(read_env(self.project / ".env"))
        server = self.server_var.get().strip()
        ps5 = self.ps5_var.get().strip()
        env.setdefault("SERVER_IP", server)
        env.setdefault("PS5_IP", ps5)

        def task() -> None:
            if remote is not None:
                backend = RemoteBackend(remote)
                try:
                    backend.connect()
                    ok, msg = backend.docker_ready()
                    self._log(msg)
                    if not ok:
                        raise RuntimeError(msg)
                    pull_ok, pull_msg = backend.ensure_base_image()
                    self._log(pull_msg)
                    if not pull_ok:
                        raise RuntimeError(f"Не удалось загрузить nginx:alpine: {pull_msg[-1200:]}")
                    self._log("Загрузка файлов и пересборка удалённого сервиса (данные сохраняются)…")
                    backend.upload_app(self.project)
                    rc, out = backend.compose_up(build=True)
                    if rc != 0:
                        raise RuntimeError(f"docker compose завершился с кодом {rc}:\n{out[-1500:]}")
                    self._wait_http(f"http://{server}/healthz")
                finally:
                    backend.close()
            else:
                ok, msg = docker_ready()
                self._log(msg)
                if not ok:
                    raise RuntimeError("Docker не запущен.")
                pref, _ = compose_prefix()
                if not pref:
                    raise RuntimeError("Docker Compose не найден.")
                self._log("Пересборка образа и перезапуск сервиса (данные сохраняются)…")
                self._run_streaming(
                    pref
                    + ["-p", "ps5-jailbreak", "-f", str(self.compose_file), "up", "-d", "--build"],
                    env=env,
                )
                self._wait_http("http://127.0.0.1/healthz")
            self.service_running = True
            self.service_state = "running"
            self.store.update(self.store.active_id(), server_ip=server, ps5_ip=ps5, installed=True)
            self.q.put(("target", None))
            self._log("Сервис обновлён. .env, volumes, downloads, pkgs и components.json сохранены.")
            try:
                shortcut = create_update_shortcut()
                if shortcut:
                    self._log(f"Ярлык управления обновлениями: {shortcut}")
            except Exception as exc:  # noqa: BLE001
                self._log(f"Не удалось создать ярлык на рабочем столе: {exc}")

        self._start_task("Обновление сервиса", task)

    def _stop(self) -> None:
        remote = self.remote_cfg
        if remote is not None and not self._ensure_remote_credentials():
            return

        def task() -> None:
            if remote is not None:
                backend = RemoteBackend(remote)
                try:
                    backend.connect()
                    rc, out = backend.compose_down()
                    if rc != 0:
                        raise RuntimeError(out[-1500:])
                finally:
                    backend.close()
            else:
                pref, _ = compose_prefix()
                if not pref:
                    raise RuntimeError("Docker Compose не найден.")
                self._run_streaming(pref + ["-p", "ps5-jailbreak", "-f", str(self.compose_file), "down"])
            self.service_running = False
            self.service_state = "stopped"
            self.q.put(("target", None))
            self._log("Контейнеры остановлены. Данные PS5Upload и сертификат сохранены.")

        self._start_task("Остановка", task)

    def _uninstall(self) -> None:
        if not messagebox.askyesno(
            "Удалить установку",
            "Будут удалены:\n"
            "• контейнеры ps5-jailbreak-elnino и ps5-jailbreak-upload;\n"
            "• Docker-сеть и volumes (сертификат, данные PS5Upload);\n"
            "• образ ps5-jailbreak-elnino:local;\n"
            "• файл .env.\n\n"
            "Файлы в downloads/ и pkgs/ сохранятся.\n"
            "На PS5 приложение ElNino и DNS нужно убрать вручную.\n\n"
            "Продолжить?",
            icon="warning",
        ):
            return

        server = self.server_var.get().strip()
        ps5 = self.ps5_var.get().strip()
        remote = self.remote_cfg
        if remote is not None and not self._ensure_remote_credentials():
            return

        def task() -> None:
            if remote is not None:
                backend = RemoteBackend(remote)
                try:
                    backend.connect()
                    rc, out = backend.compose_down(volumes=True, orphans=True)
                    if rc != 0:
                        raise RuntimeError(out[-1500:])
                    backend.remove_file(".env")
                    rc2, out2 = backend.remove_app_image()
                    if rc2 != 0:
                        self._log(out2)
                finally:
                    backend.close()
                self.service_running = False
                self.service_state = "not_installed"
                self.store.mark_installed(self.store.active_id(), False)
                self.q.put(("target", None))
                self._log("Удалённая установка удалена. downloads/ и pkgs/ на сервере сохранены.")
                self._log("На PS5 удалите приложение ElNino eymenhuda's Fork и верните DNS на автоматический.")
                return
            env = os.environ.copy()
            env.update(read_env(self.project / ".env"))
            env.setdefault("SERVER_IP", server)
            env.setdefault("PS5_IP", ps5)
            pref, _ = compose_prefix()
            if not pref:
                raise RuntimeError("Docker Compose не найден.")
            self._run_streaming(
                pref + ["-p", "ps5-jailbreak", "-f", str(self.compose_file), "down", "-v", "--remove-orphans"],
                env=env,
            )
            env_path = self.project / ".env"
            if env_path.exists():
                env_path.unlink()
                self._log("Удалён .env")
            exe = docker_exe()
            if exe:
                rc, out = run_capture([exe, "image", "rm", "ps5-jailbreak-elnino:local"], timeout=30)
                self._log(out.strip() if out.strip() else f"docker image rm rc={rc}")
            self.service_running = False
            self.service_state = "not_installed"
            self.store.mark_installed(self.store.active_id(), False)
            self.q.put(("target", None))
            self._log("Установка удалена. downloads/ и pkgs/ сохранены.")
            self._log("На PS5 удалите приложение ElNino eymenhuda's Fork и верните DNS на автоматический.")

        self._start_task("Удаление установки", task)

    def _open_ui(self) -> None:
        server = local_ipv4() if getattr(self, "install_mode", "docker") == "native" else self.server_var.get().strip()
        if not valid_ipv4(server):
            messagebox.showerror("Ошибка", "Не удалось определить LAN-IP этого ПК.")
            return
        webbrowser.open(f"http://{server}:19113")

    def _probe_service_running(self) -> bool:
        server = self.server_var.get().strip()
        if not valid_ipv4(server):
            return False
        try:
            with urllib.request.urlopen(f"http://{server}/healthz", timeout=1.0) as resp:
                return resp.status < 500
        except Exception:  # noqa: BLE001
            return False

    def _refresh_service_state(self) -> None:
        inst = self.store.active()
        if inst.get("kind") == "remote":
            installed = bool(inst.get("installed"))
        else:
            installed = (self.project / ".env").is_file()
        running = self._probe_service_running()
        if not installed and running and inst.get("kind") == "remote":
            installed = True
            self.store.update(self.store.active_id(), installed=True)
        if not installed:
            self.service_running = False
            self.service_state = "not_installed"
        else:
            self.service_running = running
            self.service_state = "running" if self.service_running else "stopped"
        self._update_target_ui()

    def _apply_action_buttons(self) -> None:
        if not self.action_buttons:
            return
        state = self.service_state
        if state == "running":
            visible = {"stop", "open", "update", "autoloader", "guide", "uninstall"}
        elif state == "stopped":
            visible = {"update", "guide", "uninstall"}
        else:
            visible = {"install", "guide"}
        for button in self.action_buttons.values():
            button.pack_forget()
        for key in ("install", "stop", "open", "update"):
            if key in visible and key in self.action_buttons:
                self.action_buttons[key].pack(side="left", padx=(0, 8))
        for key in ("autoloader", "guide"):
            if key in visible and key in self.action_buttons:
                self.action_buttons[key].pack(side="left", padx=(0, 8))
        if "uninstall" in visible and "uninstall" in self.action_buttons:
            self.action_buttons["uninstall"].pack(side="right")
        if "update" in self.action_buttons:
            self.action_buttons["update"].configure(text="Запустить / обновить" if state == "stopped" else "Обновить сервис")

    def _update_target_ui(self) -> None:
        if getattr(self, "install_mode", "docker") == "native":
            self.target_var.set(f"{native_service_name()} (без Docker)")
            state = self._native_service_state()
            self.target_status_var.set(
                {"running": "Служба работает", "stopped": "Служба остановлена", "missing": "Служба не установлена"}.get(state, "Служба не установлена")
            )
            color = "#047857" if state == "running" else ("#b45309" if state == "stopped" else "#b91c1c")
            if self.target_status_lbl:
                self.target_status_lbl.configure(foreground=color)
            self.config_context_var.set(f"Native-режим: {native_service_name()}")
            local = local_ipv4() or ""
            self.server_var.set(local)
            self.active_mode_var.set(f"Активный сервер: {native_service_name()} · этот ПК {local or '—'}")
            self._update_home_primary()
            return
        inst = self.store.active()
        if inst.get("kind") == "remote":
            server_ip = str(inst.get("server_ip") or (inst.get("host") if valid_ipv4(str(inst.get("host") or "")) else ""))
            self.target_var.set(f"Удалённый сервер: {inst.get('user')}@{inst.get('host')}" + (f"  |  DNS {server_ip}" if server_ip else ""))
            installed = bool(inst.get("installed"))
            has_creds = bool(self.remote_cfg and (self.remote_cfg.password or self.remote_cfg.key_path))
            if not installed:
                base = "Docker готов — можно устанавливать" if self.docker_ok else "Не установлено"
            else:
                base = "Установлено и работает" if self.service_running else "Установлено, остановлено"
            self.target_status_var.set(base + ("" if has_creds else " - нужен SSH-пароль"))
            color = "#047857" if ((installed and self.service_running and has_creds) or (not installed and self.docker_ok)) else ("#b45309" if installed else "#b91c1c")
            if server_ip:
                self.server_var.set(server_ip)
            self.active_mode_var.set(f"Активный сервер: Docker · {server_ip or inst.get('host')}")
        else:
            self.target_var.set("Этот компьютер - локальный Docker")
            installed = (self.project / ".env").is_file()
            base = "Не установлено" if not installed else ("Установлено и работает" if self.service_running else "Установлено, остановлено")
            self.target_status_var.set(base)
            local = local_ipv4() or ""
            self.server_var.set(local)
            self.active_mode_var.set(f"Активный сервер: Docker · этот ПК {local or '—'}")
            color = "#047857" if (installed and self.service_running) else ("#b45309" if installed else "#b91c1c")
        if self.target_status_lbl:
            self.target_status_lbl.configure(foreground=color)
        self.config_context_var.set("Настройки применяются к: " + self.target_var.get())
        if inst.get("kind") == "remote":
            if hasattr(self, "docker_frame"):
                self.docker_frame.configure(text=f"Docker на сервере {inst.get('host')}")
            if hasattr(self, "docker_btn"):
                self.docker_btn.configure(text="Проверить Docker на сервере")
            if hasattr(self, "docker_install_btn") and self.docker_install_btn.winfo_manager():
                self.docker_install_btn.pack_forget()
        else:
            if hasattr(self, "docker_frame"):
                self.docker_frame.configure(text="Docker на этом компьютере")
            if hasattr(self, "docker_btn"):
                self.docker_btn.configure(text="Проверить Docker")
            self._update_docker_install_button()
        self._apply_action_buttons()
        self._update_home_primary()

    def _remote_install_preflight(self) -> tuple[bool, bool]:
        """Check Docker before install; offer to install it when missing."""
        if not self.remote_cfg:
            return True, False
        if not self._ensure_remote_credentials():
            return False, False
        backend = RemoteBackend(self.remote_cfg)
        try:
            backend.connect()
            ok, msg = backend.docker_ready()
        except Exception as exc:  # noqa: BLE001
            messagebox.showerror("Docker", f"Не удалось проверить Docker: {exc}", parent=self.window)
            return False, False
        finally:
            backend.close()
        if ok:
            return True, False
        if not messagebox.askyesno(
            "Docker не найден",
            f"{msg}\n\nУстановить Docker Engine + Compose автоматически на этом сервере?\n\n"
            "Нужен root; установка может занять 1–3 минуты.",
            parent=self.window,
        ):
            return False, False
        self._log("Docker не найден — будет установлен перед установкой сервиса.")
        return True, True

    def _ensure_remote_credentials(self) -> bool:
        if not self.remote_cfg or self.remote_cfg.password or self.remote_cfg.key_path:
            return True
        inst_id = self.store.active_id()
        saved = load_password(inst_id)
        if saved:
            self.remote_cfg.password = saved
            self.remote_passwords[inst_id] = saved
            self._update_target_ui()
            return True
        password = simpledialog.askstring(
            "SSH-пароль",
            f"Введите SSH-пароль для {self.remote_cfg.user}@{self.remote_cfg.host}.\n"
            "По умолчанию пароль хранится только в памяти до закрытия установщика.",
            show="•",
            parent=self.window,
        )
        if not password:
            messagebox.showwarning("SSH-пароль", "Без SSH-пароля удалённая операция невозможна.", parent=self.window)
            return False
        self.remote_cfg.password = password
        self.remote_passwords[inst_id] = password
        if can_save_password():
            if messagebox.askyesno(
                "Запомнить SSH-пароль?",
                "Сохранить пароль для этого сервера в защищённом хранилище ОС?\n"
                "Windows — DPAPI текущего пользователя; Linux — системный keyring.",
                parent=self.window,
            ):
                if not save_password(inst_id, password):
                    self._log("Не удалось сохранить SSH-пароль.")
        self._update_target_ui()
        return True

    def activate_instance(self, instance_id: str, password: str | None = None) -> None:
        inst = self.store.get(instance_id)
        if not inst:
            return
        self.store.set_active(instance_id)
        self.docker_ok = False
        if inst.get("kind") == "remote":
            if password is not None:
                self.remote_passwords[instance_id] = password
            pw = password if password is not None else (self.remote_passwords.get(instance_id, "") or load_password(instance_id))
            if pw:
                self.remote_passwords[instance_id] = pw
            self.remote_cfg = RemoteConfig(
                host=str(inst.get("host") or ""),
                port=int(inst.get("port") or 22),
                user=str(inst.get("user") or "root"),
                password=pw,
                key_path=str(inst.get("key_path") or ""),
                remote_dir=str(inst.get("remote_dir") or "/root/ps5-jailbreak"),
            )
            server = str(inst.get("server_ip") or (inst.get("host") if valid_ipv4(str(inst.get("host") or "")) else ""))
            if server:
                self.server_var.set(server)
            if inst.get("ps5_ip"):
                self.ps5_var.set(str(inst["ps5_ip"]))
            self.mode_var.set(f"Режим: удалённый сервер {inst.get('user')}@{inst.get('host')}")
            self._log(f"Выбрана установка: {inst.get('user')}@{inst.get('host')} ({inst.get('remote_dir')})")
        else:
            self.remote_cfg = None
            env = read_env(self.project / ".env")
            self.server_var.set(str(inst.get("server_ip") or env.get("SERVER_IP") or local_ipv4()))
            self.ps5_var.set(str(inst.get("ps5_ip") or env.get("PS5_IP") or "192.168.1.50"))
            self.mode_var.set("Режим: локальный Docker")
            self._log("Выбрана локальная установка.")
        for attr in ("updates_panel", "instances_panel"):
            panel = getattr(self, attr, None)
            if panel is not None:
                panel.destroy()
                setattr(self, attr, None)
        self._refresh_service_state()
        if self.remote_cfg and not (self.remote_cfg.password or self.remote_cfg.key_path):
            self._apply_docker_state(False, "Удалённый сервер — нужен SSH-пароль")
        else:
            self._refresh_docker()

    def _open_instances(self) -> None:
        self._show_instances()

    def _open_remote_dialog(self) -> None:
        win = RemoteDialog(self)
        win.lift()

    def sync_remote_component(self, comp: dict, tag: str) -> None:
        if not self.remote_cfg:
            return
        backend = RemoteBackend(self.remote_cfg)
        try:
            backend.connect()
            local_target = self.project / comp["target"]
            if not local_target.is_file():
                raise FileNotFoundError(local_target)
            backend.upload_file(local_target, comp["target"])
            if comp["key"] == "payloadmanager":
                backend.upload_file(self.project / "web" / "site" / "src" / "main.js", "web/site/src/main.js")
            remote_versions: dict = {}
            if backend.exists(COMPONENTS_FILE):
                try:
                    remote_versions = json.loads(backend.read_text(COMPONENTS_FILE))
                except (OSError, ValueError):
                    remote_versions = {}
            remote_versions[comp["key"]] = tag
            backend.write_text(COMPONENTS_FILE, json.dumps(remote_versions, indent=2, ensure_ascii=False) + "\n")
            if comp.get("env_tag"):
                if not backend.exists(".env"):
                    raise RuntimeError("На удалённом сервере нет .env — сначала установите сервис.")
                env_text = backend.read_text(".env")
                backend.write_text(".env", set_env_tag_text(env_text, tag))
                rc, out = backend.compose_up(build=False, service="ps5upload")
                if rc != 0:
                    raise RuntimeError(f"Не удалось обновить PS5Upload: {out[-1200:]}")
        finally:
            backend.close()

    def sync_remote_pr54(self, enabled: bool) -> None:
        if not self.remote_cfg:
            return
        backend = RemoteBackend(self.remote_cfg)
        try:
            backend.connect()
            for rel in PR54_FILES:
                backend.upload_file(self.project / "web" / "site" / Path(rel), f"web/site/{rel}")
            backend.upload_file(self.project / PATCH_STATE_FILE, PATCH_STATE_FILE)
        finally:
            backend.close()

    def _open_updates_on_start(self) -> None:
        if not self.start_in_updates:
            return
        if not self.mode_was_chosen:
            self.window.after(250, self._open_updates_on_start)
            return
        self.start_in_updates = False
        if self.remote_cfg and not (self.remote_cfg.password or self.remote_cfg.key_path):
            self.window.deiconify()
            if not self._ensure_remote_credentials():
                return
        self.window.title("PS5 Jailbreak Обновления")
        self._show_updates()
        self.window.deiconify()
        self.window.lift()

    def _open_components(self, standalone: bool = False) -> "ComponentsPanel | None":
        self._show_updates()
        return getattr(self, "updates_panel", None)

    def _send_autoloader(self) -> None:
        ip = self.ps5_var.get().strip()
        if not valid_ipv4(ip):
            messagebox.showerror("Ошибка", "Введите корректный IPv4 PS5.")
            return
        payload = self.project / AUTOLOADER_REL
        if not payload.is_file():
            messagebox.showerror("Ошибка", f"Файл не найден: {payload}")
            return

        def task() -> None:
            self._log(f"Отправка {payload.name} на {ip}:9021")
            try:
                with socket.create_connection((ip, 9021), timeout=3) as sock:
                    sock.sendall(payload.read_bytes())
                    try:
                        sock.shutdown(socket.SHUT_WR)
                    except OSError:
                        pass
                    self._log(f"Отправлено {payload.stat().st_size} байт.")
                    self._log("На PS5 откроется установщик. Дождитесь окончания кэширования и перезагрузите PS5.")
            except OSError as exc:
                raise RuntimeError(f"Не удалось подключиться к {ip}:9021 ({exc}). Сначала запустите ElNino на PS5.") from exc

        self._start_task("Установка автозагрузчика", task)

    def _open_guide(self) -> None:
        for rel in GUIDE_RELS:
            p = self.project / rel
            if p.is_file():
                try:
                    open_path(p)
                    return
                except Exception as exc:  # noqa: BLE001
                    messagebox.showerror("Ошибка", str(exc))
                    return
        messagebox.showinfo("Руководство", "Файл руководства не найден рядом с установщиком.")

    def _refresh_guide_button(self) -> None:
        self._guide_exists = any((self.project / rel).is_file() for rel in GUIDE_RELS)

    def _show_logs(self) -> None:
        remote = self.remote_cfg
        if remote is not None and not self._ensure_remote_credentials():
            return
        local_env = self.project / ".env"
        if remote is None and not local_env.is_file():
            self.append_log("\nЖурнал: сервис ещё не установлен — показывать нечего.")
            return

        def task() -> None:
            if remote is not None:
                backend = RemoteBackend(remote)
                try:
                    backend.connect()
                    if not backend.exists(".env"):
                        self._log("Журнал: сервис ещё не установлен (нет .env) — показывать нечего.")
                        return
                    rc, out = backend.compose_logs(200)
                    if out.strip():
                        self._log(out)
                    if rc != 0:
                        self._log(f"docker compose logs завершился с кодом {rc}")
                finally:
                    backend.close()
                return
            pref, _ = compose_prefix()
            if not pref:
                raise RuntimeError("Docker Compose не найден.")
            self._run_streaming(pref + ["-p", "ps5-jailbreak", "-f", str(self.compose_file), "logs", "--tail", "200"])

        self._start_task("Журнал", task)

    def run(self) -> None:
        self.window.mainloop()


def cli_check() -> int:
    root = project_root()
    print(f"project={root}")
    print(f"compose_exists={(root / PROJECT_FILE).is_file()}")
    print(f"docker={docker_exe()}")
    print(f"docker_ready={docker_ready()}")
    print(f"compose={compose_prefix()}")
    print(f"server_ip={ipv4_or_none(local_ipv4())}")
    return 0


def ipv4_or_none(value: str) -> str:
    return value if valid_ipv4(value) else "invalid"


def main() -> int:
    if "--check" in sys.argv:
        return cli_check()
    app = InstallerApp()
    app.run()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

