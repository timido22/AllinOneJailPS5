from __future__ import annotations

import base64
import ctypes
import hashlib
import json
import os
import time
from pathlib import Path


LOCAL_ID = "local"
SECRETS_FILE = "secrets.json"
SETTINGS_FILE = "settings.json"
KEYRING_SERVICE = "PS5Jailbreak"


def load_install_mode() -> str:
    path = config_dir() / SETTINGS_FILE
    try:
        if path.is_file():
            raw = json.loads(path.read_text(encoding="utf-8"))
            mode = str(raw.get("mode") or "")
            if mode in ("docker", "native"):
                return mode
    except (OSError, ValueError):
        pass
    return ""


def save_install_mode(mode: str) -> None:
    if mode not in ("docker", "native"):
        return
    path = config_dir() / SETTINGS_FILE
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"mode": mode}, indent=2) + "\n", encoding="utf-8")
    except OSError:
        pass


def _keyring():
    try:
        import keyring  # type: ignore

        return keyring
    except Exception:  # noqa: BLE001
        return None


def can_save_password() -> bool:
    if os.name == "nt":
        return True
    return _keyring() is not None


class _DataBlob(ctypes.Structure):
    _fields_ = [("cbData", ctypes.c_uint32), ("pbData", ctypes.POINTER(ctypes.c_char))]


def _blob(data: bytes) -> tuple[_DataBlob, ctypes.Array]:
    buf = ctypes.create_string_buffer(data, len(data))
    return _DataBlob(len(data), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char))), buf


def _dpapi_protect(data: bytes) -> bytes:
    blob, _buf = _blob(data)
    out = _DataBlob()
    if not ctypes.windll.crypt32.CryptProtectData(ctypes.byref(blob), None, None, None, None, 0, ctypes.byref(out)):
        raise OSError("CryptProtectData failed")
    try:
        return ctypes.string_at(out.pbData, out.cbData)
    finally:
        ctypes.windll.kernel32.LocalFree(out.pbData)


def _dpapi_unprotect(data: bytes) -> bytes:
    blob, _buf = _blob(data)
    out = _DataBlob()
    if not ctypes.windll.crypt32.CryptUnprotectData(ctypes.byref(blob), None, None, None, None, 0, ctypes.byref(out)):
        raise OSError("CryptUnprotectData failed")
    try:
        return ctypes.string_at(out.pbData, out.cbData)
    finally:
        ctypes.windll.kernel32.LocalFree(out.pbData)


def _read_secrets() -> dict[str, str]:
    path = config_dir() / SECRETS_FILE
    if not path.is_file():
        return {}
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        return raw if isinstance(raw, dict) else {}
    except (OSError, ValueError):
        return {}


def _write_secrets(data: dict[str, str]) -> None:
    path = config_dir() / SECRETS_FILE
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def load_password(instance_id: str) -> str:
    """Return a saved SSH password: Windows DPAPI or the OS keyring on Linux."""
    if not instance_id:
        return ""
    if os.name == "nt":
        encoded = _read_secrets().get(instance_id)
        if not encoded:
            return ""
        try:
            return _dpapi_unprotect(base64.b64decode(encoded)).decode("utf-8")
        except Exception:  # noqa: BLE001
            return ""
    kr = _keyring()
    if kr is None:
        return ""
    try:
        return str(kr.get_password(KEYRING_SERVICE, instance_id) or "")
    except Exception:  # noqa: BLE001
        return ""


def save_password(instance_id: str, password: str) -> bool:
    """Save an SSH password encrypted with DPAPI (Windows) or the OS keyring."""
    if not instance_id or not password:
        return False
    if os.name == "nt":
        try:
            data = _read_secrets()
            data[instance_id] = base64.b64encode(_dpapi_protect(password.encode("utf-8"))).decode("ascii")
            _write_secrets(data)
            return True
        except Exception:  # noqa: BLE001
            return False
    kr = _keyring()
    if kr is None:
        return False
    try:
        kr.set_password(KEYRING_SERVICE, instance_id, password)
        return True
    except Exception:  # noqa: BLE001
        return False


def delete_password(instance_id: str) -> None:
    if not instance_id:
        return
    if os.name == "nt":
        data = _read_secrets()
        if instance_id in data:
            data.pop(instance_id, None)
            try:
                _write_secrets(data)
            except OSError:
                pass
        return
    kr = _keyring()
    if kr is None:
        return
    try:
        kr.delete_password(KEYRING_SERVICE, instance_id)
    except Exception:  # noqa: BLE001
        pass


def config_dir() -> Path:
    if os.name == "nt":
        base = os.environ.get("APPDATA")
        return (Path(base) if base else Path.home() / "AppData" / "Roaming") / "PS5Jailbreak"
    base = os.environ.get("XDG_CONFIG_HOME")
    return (Path(base) if base else Path.home() / ".config") / "ps5-jailbreak"


class InstanceStore:
    """Persistent list of local and remote installations (never stores passwords)."""

    def __init__(self, project: Path) -> None:
        self.project = Path(project)
        self.path = config_dir() / "instances.json"
        self.legacy_path = self.project / "instances.json"
        self.data: dict = {"version": 1, "active": LOCAL_ID, "instances": {}}
        self.load()

    def load(self) -> None:
        migrated = False
        if self.path.is_file():
            try:
                raw = json.loads(self.path.read_text(encoding="utf-8"))
                if isinstance(raw, dict):
                    self.data = raw
            except (OSError, ValueError):
                pass
        elif self.legacy_path.is_file():
            try:
                raw = json.loads(self.legacy_path.read_text(encoding="utf-8"))
                if isinstance(raw, dict):
                    self.data = raw
                    migrated = True
            except (OSError, ValueError):
                pass
        self.data.setdefault("version", 1)
        self.data.setdefault("active", LOCAL_ID)
        self.data.setdefault("instances", {})
        if LOCAL_ID not in self.data["instances"]:
            self.data["instances"][LOCAL_ID] = {
                "id": LOCAL_ID,
                "name": "Этот компьютер",
                "kind": "local",
                "server_ip": "",
                "ps5_ip": "",
                "installed": (self.project / ".env").is_file(),
                "last_used": 0,
            }
        local = self.data["instances"][LOCAL_ID]
        local["installed"] = (self.project / ".env").is_file()
        if self.data.get("active") not in self.data["instances"]:
            self.data["active"] = LOCAL_ID
        self.save()

    def save(self) -> None:
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self.path.write_text(json.dumps(self.data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        except OSError:
            pass

    def instances(self) -> list[dict]:
        items = list(self.data["instances"].values())
        items.sort(key=lambda x: (x.get("kind") != "local", str(x.get("name", "")).lower()))
        return items

    def get(self, instance_id: str | None) -> dict | None:
        return self.data["instances"].get(instance_id or self.data.get("active"))

    def active_id(self) -> str:
        return str(self.data.get("active") or LOCAL_ID)

    def active(self) -> dict:
        return self.data["instances"].get(self.active_id()) or self.data["instances"][LOCAL_ID]

    def set_active(self, instance_id: str) -> None:
        if instance_id in self.data["instances"]:
            self.data["active"] = instance_id
            self.data["instances"][instance_id]["last_used"] = int(time.time())
            self.save()

    def add_local(self, server_ip: str = "", ps5_ip: str = "", installed: bool | None = None) -> str:
        local = self.data["instances"][LOCAL_ID]
        if server_ip:
            local["server_ip"] = server_ip
        if ps5_ip:
            local["ps5_ip"] = ps5_ip
        if installed is None:
            installed = (self.project / ".env").is_file()
        local["installed"] = bool(installed)
        self.set_active(LOCAL_ID)
        return LOCAL_ID

    def upsert_remote(
        self,
        host: str,
        port: int,
        user: str,
        key_path: str,
        remote_dir: str,
        server_ip: str = "",
        ps5_ip: str = "",
        installed: bool = False,
    ) -> str:
        key = f"{user}@{host}:{port}:{remote_dir}".encode("utf-8")
        instance_id = "remote-" + hashlib.sha1(key).hexdigest()[:12]
        existing = self.data["instances"].get(instance_id, {})
        self.data["instances"][instance_id] = {
            "id": instance_id,
            "name": f"{user}@{host}",
            "kind": "remote",
            "host": host,
            "port": int(port),
            "user": user,
            "key_path": key_path,
            "remote_dir": remote_dir,
            "server_ip": server_ip or str(existing.get("server_ip") or (host if _is_ipv4(host) else "")),
            "ps5_ip": ps5_ip or str(existing.get("ps5_ip") or ""),
            "installed": bool(installed or existing.get("installed")),
            "last_used": int(time.time()),
        }
        self.set_active(instance_id)
        return instance_id

    def update(self, instance_id: str, **fields) -> None:
        inst = self.data["instances"].get(instance_id)
        if inst is None:
            return
        inst.update(fields)
        self.save()

    def mark_installed(self, instance_id: str, installed: bool = True) -> None:
        self.update(instance_id, installed=bool(installed))

    def remove(self, instance_id: str) -> bool:
        if instance_id == LOCAL_ID or instance_id not in self.data["instances"]:
            return False
        del self.data["instances"][instance_id]
        if self.data.get("active") == instance_id:
            self.data["active"] = LOCAL_ID
        self.save()
        return True


def _is_ipv4(value: str) -> bool:
    parts = value.split(".")
    if len(parts) != 4:
        return False
    try:
        return all(0 <= int(p) <= 255 for p in parts)
    except ValueError:
        return False
