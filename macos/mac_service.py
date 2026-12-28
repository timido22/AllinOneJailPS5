#!/usr/bin/env python3
"""LaunchAgent control for PS5 Jailbreak native mode on macOS.

A per-user agent (no sudo): macOS lets a normal user bind low ports on 0.0.0.0,
so the helper listens on the wildcard address and answers DNS with the LAN IP.
"""
from __future__ import annotations

import os
import plistlib
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path

LABEL = "com.ps5jailbreak.native"


def plist_path() -> Path:
    return Path.home() / "Library" / "LaunchAgents" / f"{LABEL}.plist"


def render_plist(program: str, root: str, log_dir: str) -> str:
    log = Path(log_dir)
    data = {
        "Label": LABEL,
        "ProgramArguments": [str(program)],
        "WorkingDirectory": str(root),
        "RunAtLoad": True,
        "KeepAlive": True,
        "ProcessType": "Background",
        "StandardOutPath": str(log / "launchd.out.log"),
        "StandardErrorPath": str(log / "launchd.err.log"),
        "EnvironmentVariables": {"PATH": "/usr/local/bin:/opt/homebrew/bin:/usr/bin:/bin:/usr/sbin:/sbin"},
    }
    return plistlib.dumps(data, fmt=plistlib.FMT_XML, sort_keys=False).decode("utf-8")


def _uid() -> int:
    return os.getuid()


def _target() -> str:
    return f"gui/{_uid()}/{LABEL}"


def _state_for(path: Path) -> str:
    if not path.is_file():
        return "missing"
    try:
        r = subprocess.run(["launchctl", "print", _target()], capture_output=True, text=True, timeout=10)
        return "running" if r.returncode == 0 else "stopped"
    except Exception:  # noqa: BLE001
        return "stopped"


def service_state() -> str:
    return _state_for(plist_path())


def _port_open(port: int, host: str = "127.0.0.1", timeout: float = 0.4) -> bool:
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def ports_busy(ports: tuple[int, ...] = (53, 80, 443, 19113)) -> list[int]:
    busy: list[int] = []
    for p in ports:
        if _port_open(p):
            busy.append(p)
            continue
        if p == 53:
            s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            try:
                s.bind(("0.0.0.0", 53))
            except OSError:
                busy.append(p)
            finally:
                s.close()
    return sorted(set(busy))


def _run(args: list[str], timeout: float = 15.0) -> tuple[int, str]:
    try:
        r = subprocess.run(args, capture_output=True, text=True, timeout=timeout)
        return r.returncode, ((r.stdout or "") + (r.stderr or "")).strip()
    except Exception as exc:  # noqa: BLE001
        return 1, str(exc)


def install(program: str, root: str, timeout: float = 12.0) -> tuple[bool, str]:
    log_dir = Path(root) / "native" / "logs"
    log_dir.mkdir(parents=True, exist_ok=True)
    plist = plist_path()
    plist.parent.mkdir(parents=True, exist_ok=True)
    text = render_plist(program, root, str(log_dir))
    tmp = plist.with_suffix(".tmp")
    tmp.write_text(text, encoding="utf-8")
    os.chmod(tmp, 0o644)
    os.replace(tmp, plist)
    plutil = "/usr/bin/plutil"
    if os.path.exists(plutil):
        rc, out = _run([plutil, "-lint", str(plist)])
        if rc != 0:
            return False, f"plutil: {out}"
    _run(["launchctl", "bootout", _target()])
    time.sleep(0.3)
    rc, out = _run(["launchctl", "bootstrap", f"gui/{_uid()}", str(plist)])
    if rc != 0:
        return False, out or "launchctl bootstrap failed"
    _run(["launchctl", "kickstart", "-k", _target()])
    deadline = time.time() + timeout
    while time.time() < deadline:
        if _state_for(plist) == "running" and (_port_open(19113) or _port_open(80)):
            return True, "Служба macOS запущена"
        time.sleep(0.3)
    err = log_dir / "launchd.err.log"
    tail = ""
    try:
        if err.is_file():
            tail = err.read_text(encoding="utf-8", errors="replace")[-500:].strip()
    except OSError:
        pass
    if _state_for(plist) == "running":
        return True, "Служба macOS запущена"
    return False, tail or "Служба не ответила за отведённое время"


def stop(timeout: float = 8.0) -> tuple[bool, str]:
    state = service_state()
    if state != "running":
        return True, "Служба уже остановлена"
    rc, out = _run(["launchctl", "bootout", _target()])
    deadline = time.time() + timeout
    while time.time() < deadline:
        if service_state() != "running":
            break
        time.sleep(0.3)
    for _ in range(int(timeout / 0.3)):
        if not any(_port_open(p) for p in (53, 80, 443, 19113)):
            break
        time.sleep(0.3)
    if service_state() == "running":
        return False, out or "Не удалось остановить службу"
    return True, "Служба остановлена"


def uninstall() -> tuple[bool, str]:
    stop()
    plist = plist_path()
    try:
        if plist.exists():
            plist.unlink()
    except OSError as exc:
        return False, str(exc)
    return True, "Служба macOS удалена"


def _self_test() -> int:
    text = render_plist("/tmp/prog", "/tmp/root", "/tmp/root/native/logs")
    data = plistlib.loads(text.encode("utf-8"))
    assert data["Label"] == LABEL
    assert data["ProgramArguments"] == ["/tmp/prog"]
    assert data["WorkingDirectory"] == "/tmp/root"
    assert data["RunAtLoad"] is True and data["KeepAlive"] is True
    assert data["StandardOutPath"].endswith("launchd.out.log")
    assert data["StandardErrorPath"].endswith("launchd.err.log")
    with tempfile.TemporaryDirectory() as td:
        p = Path(td) / "x.plist"
        p.write_text(text, encoding="utf-8")
        rc, out = _run(["/usr/bin/plutil", "-lint", str(p)]) if os.path.exists("/usr/bin/plutil") else (0, "")
        assert rc == 0, out
        assert _state_for(Path(td) / "missing.plist") == "missing"
    assert isinstance(ports_busy(), list)
    print("self-test OK")
    return 0


def main() -> int:
    root = Path(__file__).resolve().parent.parent
    if "--self-test" in sys.argv:
        return _self_test()
    if "--status" in sys.argv:
        print(service_state())
        return 0
    if "--install" in sys.argv:
        ok, out = install(str(root / "native" / "PS5JailbreakServiceMac"), str(root))
        print(out)
        return 0 if ok else 1
    if "--stop" in sys.argv:
        ok, out = stop()
        print(out)
        return 0 if ok else 1
    if "--uninstall" in sys.argv:
        ok, out = uninstall()
        print(out)
        return 0 if ok else 1
    print("usage: mac_service.py --status|--install|--stop|--uninstall|--self-test")
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
