#!/usr/bin/env python3
"""macOS entry point for PS5 Jailbreak Installer.

The Tk GUI lives in ../installer and is the upstream cross-platform code.
This wrapper adapts it to macOS:
  * project_root() looks next to the .app (sys.executable is inside Contents/MacOS when frozen);
  * Docker is searched in the usual macOS locations (Finder launches with a bare PATH);
  * native mode ("Служба") runs through a per-user LaunchAgent: macOS allows a normal
    user to bind low ports only on the wildcard address, so the helper listens on
    0.0.0.0 and no administrator rights are needed;
  * CA bundle for HTTPS: a python.org Python relocated outside /Library/Frameworks
    has no openssl cert.pem, so GitHub calls fail with CERTIFICATE_VERIFY_FAILED;
  * a few Mac-only UI tweaks (13" screen height, Docker hint, native log viewer).
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

DOCKER_CANDIDATES = (
    "/usr/local/bin/docker",
    "/opt/homebrew/bin/docker",
    "/Applications/Docker.app/Contents/Resources/bin/docker",
    "~/.docker/bin/docker",
    "~/.rd/bin/docker",
    "/usr/local/bin/docker-compose",
    "/opt/homebrew/bin/docker-compose",
    "/opt/homebrew/bin/podman",
)
NATIVE_HELPER_REL = "native/PS5JailbreakServiceMac"
MACOS_LABEL = "Служба macOS"


def bundle_dir() -> Path | None:
    """Distribution folder containing PS5JailbreakSetup.app, if frozen."""
    exe = Path(sys.executable).resolve()
    # <dir>/PS5JailbreakSetup.app/Contents/MacOS/<exe> -> <dir>
    if exe.parent.name == "MacOS" and exe.parent.parent.name == "Contents" and exe.parent.parent.parent.suffix == ".app":
        return exe.parent.parent.parent.parent
    return None


def project_root() -> Path:
    here = Path(sys.executable if getattr(sys, "frozen", False) else __file__).resolve()
    candidates: list[Path] = []
    dist = bundle_dir()
    if dist is not None:
        candidates += [dist, dist / "app"]
    candidates += [HERE.parent, HERE.parent.parent, HERE, Path.cwd(), Path.cwd() / "app"]
    for candidate in candidates:
        if (candidate / "docker-compose.user.yml").is_file():
            return candidate.resolve()
    return dist if dist is not None else HERE.parent


def find_docker() -> str | None:
    import shutil

    found = shutil.which("docker")
    if found:
        return found
    for raw in DOCKER_CANDIDATES:
        path = os.path.expanduser(raw)
        if os.path.isfile(path) and os.access(path, os.X_OK):
            return path
    return None


# --------------------------------------------------------------------------- #
# macOS native service (LaunchAgent, no Docker, no sudo)
# --------------------------------------------------------------------------- #

def _native_install(app, self) -> None:
    import mac_service

    label = MACOS_LABEL
    server = app.local_ipv4()
    ps5 = self.ps5_var.get().strip()
    if not app.valid_ipv4(server) or not app.valid_ipv4(ps5):
        app.messagebox.showerror(label, "Не удалось определить LAN-IP этого ПК или введён неверный IP PS5.")
        return
    helper = self.project / NATIVE_HELPER_REL
    if not helper.is_file():
        app.messagebox.showerror(label, "В этой сборке нет native-службы macOS.")
        return
    # Reinstall/update: our own service holds the ports, so stop it before probing.
    if mac_service.service_state() != "missing":
        mac_service.stop()
    busy = mac_service.ports_busy()
    if busy:
        app.messagebox.showerror(
            label,
            "Порты " + ", ".join(str(p) for p in busy) + " уже заняты другой программой. "
            "Остановите её и повторите установку.",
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
        ok, out = mac_service.install(str(helper), str(self.project))
        for line in (out or "").splitlines():
            if line.strip():
                self._log(line.strip())
        if not ok:
            err = self.project / "native" / "logs" / "launchd.err.log"
            hint = ""
            try:
                if err.is_file():
                    hint = err.read_text(encoding="utf-8", errors="replace")[-600:].strip()
            except OSError:
                pass
            raise RuntimeError("Установка службы не удалась. " + hint)
        self._log(f"{label} установлена. Локальный DNS: {server}")
        self._log(f"PS5Upload: http://{server}:19113")
        self.q.put(("target", None))

    self._start_task(f"Установка: {label}", task)


def _native_stop(app, self) -> None:
    import mac_service

    label = MACOS_LABEL

    def task() -> None:
        ok, out = mac_service.stop()
        if out:
            self._log(out)
        if not ok:
            raise RuntimeError("Остановка службы не удалась.")
        self.q.put(("target", None))

    self._start_task(f"Остановка: {label}", task)


def _native_uninstall(app, self) -> None:
    import mac_service

    label = MACOS_LABEL

    def task() -> None:
        ok, out = mac_service.uninstall()
        if out:
            self._log(out)
        if not ok:
            raise RuntimeError("Удаление службы не удалось.")
        self.q.put(("target", None))
        self._log(f"{label} удалена; downloads/, pkgs/ и native-data/ сохранены.")

    self._start_task(f"Удаление: {label}", task)


def _native_state(app, self) -> str:
    import mac_service

    return mac_service.service_state()


def _show_native_logs(app, self) -> None:
    def task() -> None:
        log_dir = self.project / "native" / "logs"
        files = [log_dir / name for name in ("launchd.err.log", "service.log", "engine.out.log", "engine.err.log", "launchd.out.log")]
        printed = False
        for path in files:
            if path.is_file() and path.stat().st_size > 0:
                self._log(f"--- {path.name} ---")
                try:
                    text = path.read_text(encoding="utf-8", errors="replace")[-6000:]
                except OSError as exc:
                    self._log(str(exc))
                    continue
                for line in text.splitlines()[-60:]:
                    self._log(line)
                printed = True
        if not printed:
            self._log("Журнал: служба macOS ещё не запускалась.")

    self._start_task("Журнал", task)


def _show_logs(app, self) -> None:
    if getattr(self, "install_mode", "docker") == "native":
        _show_native_logs(app, self)
        return
    original_show_logs(self)


def patch_mac_native(app) -> None:
    """Route native mode to launchd on macOS instead of systemd/pkexec."""
    app.native_service_name = lambda: MACOS_LABEL
    app.InstallerApp._native_service_state = lambda self: _native_state(app, self)
    app.InstallerApp._install_native_service = lambda self: _native_install(app, self)
    app.InstallerApp._stop_native_service = lambda self: _native_stop(app, self)
    app.InstallerApp._uninstall_native_service = lambda self: _native_uninstall(app, self)
    app.InstallerApp._show_logs = lambda self: _show_logs(app, self)
    # на macOS нет ICS/порт-53-конфликта с systemd-resolved; проверка занятости — в mac_service
    app.InstallerApp._native_udp53_owner = lambda self: ""
    app.InstallerApp._local_ports_busy = lambda self: []


def patch_docker_message(app) -> None:
    """Upstream's non-Windows daemon hint mentions systemctl; show the macOS wording."""
    original_ready = app.docker_ready

    def docker_ready() -> tuple[bool, str]:
        ok, msg = original_ready()
        if not ok and "systemctl" in msg:
            msg = "Docker установлен, но daemon не запущен (откройте Docker Desktop)"
        return ok, msg

    app.docker_ready = docker_ready


def patch_docker_hint(app) -> None:
    """Upstream's non-Windows hint is apt/dnf-specific; show the macOS one instead."""

    def install_docker(self) -> None:
        app.messagebox.showinfo(
            "Docker на macOS",
            "Установите Docker Desktop для Apple Silicon с сайта docker.com или командой:\n\n"
            "  brew install --cask docker\n\n"
            "Запустите Docker.app из папки «Программы», дождитесь статуса Running "
            "и нажмите «Проверить Docker».\n\n"
            "Docker не обязателен: режим «Служба» работает на macOS без него.",
        )

    app.InstallerApp._install_docker = install_docker


# --------------------------------------------------------------------------- #
# UI tweaks for a 13" screen (upstream window is fixed 1120x820 and min 1020x720)
# --------------------------------------------------------------------------- #

def fit_window_to_screen(app, window) -> None:
    sw, sh = window.winfo_screenwidth(), window.winfo_screenheight()
    max_w, max_h = int(sw * 0.94), int(sh * 0.88)
    try:
        w, h = window.winfo_width(), window.winfo_height()
        if w <= 1 or h <= 1:
            w, h = window.winfo_reqwidth(), window.winfo_reqheight()
        # upstream sets 1120x820; on a 1512x982 screen keep it but clamp to work area
        w, h = min(w, max_w), min(h, max_h)
        window.minsize(min(900, w), min(600, h))
        window.maxsize(max_w, max_h)
        window.geometry(f"{w}x{h}+{max(0, (sw - w) // 2)}+{max(24, (sh - h) // 2 - 20)}")
    except Exception:  # noqa: BLE001
        pass


# --------------------------------------------------------------------------- #
# HTTPS trust store
# --------------------------------------------------------------------------- #

CA_BUNDLES = (
    "/etc/ssl/cert.pem",                      # macOS system bundle (LibreSSL/OpenSSL)
    "/opt/homebrew/etc/openssl@3/cert.pem",   # Homebrew OpenSSL
    "/usr/local/etc/openssl@3/cert.pem",
)


def _has_ca_certs(ctx) -> bool:
    try:
        return bool(ctx.cert_store_stats().get("x509_ca"))
    except Exception:  # noqa: BLE001
        return False


def _ca_bundle_candidates() -> list[Path]:
    out = [Path(p) for p in CA_BUNDLES]
    # a relocated python.org install keeps its own bundle in <prefix>/etc/openssl
    out += [Path(sys.base_prefix) / "etc" / "openssl" / "cert.pem", Path(sys.prefix) / "etc" / "openssl" / "cert.pem"]
    return out


def ensure_ca_bundle() -> Path | None:
    """Point OpenSSL at a real CA bundle when this Python's default trust store is empty.

    Does nothing when the default context already has CAs (Homebrew, system Python, a normal
    python.org install) or when the user has set SSL_CERT_FILE themselves.
    Returns the bundle path that was applied, or None.
    """
    import ssl

    if os.environ.get("SSL_CERT_FILE"):
        return None
    try:
        if _has_ca_certs(ssl.create_default_context()):
            return None
    except Exception:  # noqa: BLE001
        pass
    for candidate in _ca_bundle_candidates():
        try:
            if not candidate.is_file() or candidate.stat().st_size == 0:
                continue
            ssl.create_default_context(cafile=str(candidate))
        except Exception:  # noqa: BLE001 - unreadable/invalid bundle, try the next one
            continue
        os.environ["SSL_CERT_FILE"] = str(candidate)
        # urllib caches its global opener together with the SSL context on first use
        import urllib.request

        urllib.request.install_opener(urllib.request.build_opener())
        return candidate
    return None


def patch_native_ca_bundle(app) -> None:
    """The frozen service is started by launchd without our environment; pass the bundle via config."""
    bundle = os.environ.get("SSL_CERT_FILE")
    if not bundle:
        return
    original = app.InstallerApp._write_native_config

    def _write_native_config(self, server: str, ps5: str) -> None:
        original(self, server, ps5)
        path = self.project / "native" / "native-config.json"
        try:
            data = json.loads(path.read_text(encoding="utf-8-sig"))
        except (OSError, ValueError):
            return
        data["ssl_cert_file"] = bundle
        path.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    app.InstallerApp._write_native_config = _write_native_config


# --------------------------------------------------------------------------- #

def run_gui(app) -> int:
    try:
        import mac_ui

        mac_ui.apply(app)
    except Exception as exc:  # noqa: BLE001 - UI polish must never block the installer
        print(f"mac_ui not applied: {exc}", file=sys.stderr)
    patch_mac_native(app)
    patch_docker_hint(app)
    patch_docker_message(app)
    original_app_init = app.InstallerApp.__init__
    original_center = app.InstallerApp._center_main_window

    def __init__(self, *args, **kwargs) -> None:
        original_app_init(self, *args, **kwargs)
        try:
            fit_window_to_screen(app, self.window)
        except Exception:  # noqa: BLE001
            pass

    app.InstallerApp.__init__ = __init__
    try:
        app.InstallerApp._center_main_window = lambda self: None  # wrapper positions the window
    except Exception:  # noqa: BLE001
        pass
    return app.main()


_original_show_logs = None


def main() -> int:
    global _original_show_logs
    import ps5_jailbreak_installer as app

    app.project_root = project_root
    app.docker_exe = find_docker
    ensure_ca_bundle()
    for extra in ("/usr/local/bin", "/opt/homebrew/bin", "/Applications/Docker.app/Contents/Resources/bin"):
        if os.path.isdir(extra) and extra not in os.environ.get("PATH", "").split(os.pathsep):
            os.environ["PATH"] = os.environ.get("PATH", "") + os.pathsep + extra
    os.environ.setdefault("HOME", str(Path.home()))
    _original_show_logs = app.InstallerApp._show_logs
    if "--check" in sys.argv:
        return app.main()
    patch_native_ca_bundle(app)
    return run_gui(app)


def _self_test() -> int:
    """--self-test: trust store is repaired, real GitHub calls work, other Pythons are untouched."""
    import ssl
    import urllib.request

    saved = os.environ.pop("SSL_CERT_FILE", None)
    try:
        if _has_ca_certs(ssl.create_default_context()):
            assert ensure_ca_bundle() is None, "a Python with CAs must not be changed"
        else:
            bundle = ensure_ca_bundle()
            assert bundle is not None and Path(bundle).is_file(), "no CA bundle found"
            assert os.environ["SSL_CERT_FILE"] == str(bundle)
            with urllib.request.urlopen("https://api.github.com/rate_limit", timeout=20) as resp:
                assert resp.status == 200
            # a caller's own SSL_CERT_FILE is never overridden
            os.environ["SSL_CERT_FILE"] = "/nonexistent/custom.pem"
            assert ensure_ca_bundle() is None
            assert os.environ["SSL_CERT_FILE"] == "/nonexistent/custom.pem"
            os.environ.pop("SSL_CERT_FILE", None)
    finally:
        if saved is None:
            os.environ.pop("SSL_CERT_FILE", None)
        else:
            os.environ["SSL_CERT_FILE"] = saved
    print("self-test OK")
    return 0


if __name__ == "__main__":
    if "--self-test" in sys.argv:
        raise SystemExit(_self_test())
    raise SystemExit(main())
