#!/usr/bin/env python3
"""PS5 Jailbreak native service (no Docker) for Windows / Linux / macOS.

Runs local DNS (specific LAN IP only), HTTP/HTTPS for the ElNino site,
the payload watcher and the bundled PS5Upload Windows engine.
"""
from __future__ import annotations

import ipaddress
import json
import logging
import os
import re
import signal
import socket
import socketserver
import ssl
import struct
import subprocess
import sys
import threading
import time
import urllib.request
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import unquote, urlparse

ROOT = Path(sys.executable).resolve().parent.parent if getattr(sys, "frozen", False) else Path(__file__).resolve().parent.parent
CONFIG_PATH = ROOT / "native" / "native-config.json"
LOG_DIR = ROOT / "native" / "logs"
CERT_DIR = ROOT / "native" / "certs"
DATA_DIR = ROOT / "native-data"
ENGINE_DIR = ROOT / "native" / "bin"
def _engine_bin() -> Path:
    if os.name == "nt":
        return ENGINE_DIR / "ps5upload-engine.exe"
    if sys.platform == "darwin":
        # macOS arm64 engine (upstream bundle ships x64 Linux/Windows engines only)
        for rel in ("ps5upload-engine-macos-arm64", "ps5upload-engine"):
            if (ENGINE_DIR / rel).is_file():
                return ENGINE_DIR / rel
    return ENGINE_DIR / "ps5upload-engine"


ENGINE_BIN = _engine_bin()
WEBUI_DIR = ROOT / "native" / "webui"
SITE_DIR = ROOT / "web" / "site"
PAYLOAD_DIR = SITE_DIR / "payloads"
SERVICE_NAME = "PS5JailbreakService"

# Domain routing mirrors dns/dnsmasq.conf.template.
REDIRECT_DOMAINS = {
    "manuals.playstation.net",
    "manuals.playstation.com",
    "manual.playstation.net",
    "doc.dl.playstation.net",
}
BLOCKED_SUFFIXES = (
    "playstation.net",
    "playstation.com",
    "playstationnetwork.com",
    "sonyentertainmentnetwork.com",
    "scea.com",
)

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
LOG = logging.getLogger("native")


def load_config() -> dict:
    cfg = {
        "server_ip": "127.0.0.1",
        "ps5_ip": "",
        "upstream_dns_1": "1.1.1.1",
        "upstream_dns_2": "8.8.8.8",
    }
    try:
        if CONFIG_PATH.is_file():
            raw = json.loads(CONFIG_PATH.read_text(encoding="utf-8-sig"))
            if isinstance(raw, dict):
                cfg.update(raw)
    except (OSError, ValueError):
        pass
    return cfg


def _apply_ca_bundle(cfg: dict) -> None:
    """LaunchAgent starts us without the installer's environment: use the bundle it recorded."""
    bundle = str(cfg.get("ssl_cert_file") or "").strip()
    if bundle and not os.environ.get("SSL_CERT_FILE") and Path(bundle).is_file():
        os.environ["SSL_CERT_FILE"] = bundle


def ensure_cert(server_ip: str) -> tuple[str, str]:
    CERT_DIR.mkdir(parents=True, exist_ok=True)
    cert = CERT_DIR / "manuals.crt"
    key = CERT_DIR / "manuals.key"
    marker = CERT_DIR / "server-ip"
    if cert.is_file() and key.is_file() and marker.is_file() and marker.read_text(encoding="utf-8").strip() == server_ip:
        return str(cert), str(key)
    from datetime import datetime, timedelta, timezone
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import rsa
    from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID

    private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "manuals.playstation.net")])
    now = datetime.now(timezone.utc)
    builder = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(private_key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(days=1))
        .not_valid_after(now + timedelta(days=3650))
        .add_extension(
            x509.SubjectAlternativeName(
                [
                    x509.DNSName("manuals.playstation.net"),
                    x509.DNSName("manual.playstation.net"),
                    x509.DNSName("doc.dl.playstation.net"),
                    x509.IPAddress(ipaddress.ip_address(server_ip)),
                ]
            ),
            critical=False,
        )
        .add_extension(
            x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]),
            critical=False,
        )
    )
    certificate = builder.sign(private_key, hashes.SHA256())
    key.write_bytes(
        private_key.private_bytes(
            encoding=serialization.Encoding.PEM,
            format=serialization.PrivateFormat.TraditionalOpenSSL,
            encryption_algorithm=serialization.NoEncryption(),
        )
    )
    cert.write_bytes(certificate.public_bytes(serialization.Encoding.PEM))
    marker.write_text(server_ip, encoding="utf-8")
    LOG.info("cert: generated for %s", server_ip)
    return str(cert), str(key)


# ---------- DNS ----------

def _parse_question(query: bytes):
    if len(query) < 12:
        return None
    qd = struct.unpack("!H", query[4:6])[0]
    if qd < 1:
        return None
    idx = 12
    labels: list[str] = []
    while idx < len(query):
        n = query[idx]
        idx += 1
        if n == 0:
            break
        if n & 0xC0 or idx + n > len(query):
            return None
        labels.append(query[idx:idx + n].decode("ascii", "ignore"))
        idx += n
    if idx + 4 > len(query):
        return None
    qtype, qclass = struct.unpack("!HH", query[idx:idx + 4])
    idx += 4
    return ".".join(labels).lower(), qtype, qclass, idx


def _dns_header(query: bytes, flags: int, an: int) -> bytes:
    return struct.pack("!HHHHHH", struct.unpack("!H", query[:2])[0], flags, 1, an, 0, 0)


def _answer_a(query: bytes, question: bytes, server_ip: str) -> bytes:
    answer = b"\xc0\x0c" + struct.pack("!HHIH", 1, 1, 60, 4) + socket.inet_aton(server_ip)
    return _dns_header(query, 0x8180, 1) + question + answer


def _empty(query: bytes, question: bytes) -> bytes:
    return _dns_header(query, 0x8180, 0) + question


def _nxdomain(query: bytes, question: bytes) -> bytes:
    return _dns_header(query, 0x8183, 0) + question


def _servfail(query: bytes, question: bytes) -> bytes:
    return _dns_header(query, 0x8182, 0) + question


def _forward_dns(query: bytes, upstream: str, timeout: float = 2.0) -> bytes | None:
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            sock.settimeout(timeout)
            sock.sendto(query, (upstream, 53))
            data, _ = sock.recvfrom(4096)
            return data
    except OSError:
        return None


def handle_dns(query: bytes, cfg: dict) -> bytes | None:
    parsed = _parse_question(query)
    if not parsed:
        return None
    name, qtype, _qclass, qend = parsed
    question = query[12:qend]
    if name in REDIRECT_DOMAINS:
        if qtype == 1:
            return _answer_a(query, question, cfg["server_ip"])
        return _empty(query, question)
    if any(name == suffix or name.endswith("." + suffix) for suffix in BLOCKED_SUFFIXES):
        return _nxdomain(query, question)
    for upstream in (cfg.get("upstream_dns_1"), cfg.get("upstream_dns_2")):
        if upstream:
            data = _forward_dns(query, str(upstream))
            if data:
                return data
    return _servfail(query, question)


class DNSUDPHandler(socketserver.BaseRequestHandler):
    def handle(self) -> None:
        data, sock = self.request
        resp = handle_dns(data, self.server.cfg)  # type: ignore[attr-defined]
        if resp:
            sock.sendto(resp, self.client_address)


class DNSTCPHandler(socketserver.BaseRequestHandler):
    def handle(self) -> None:
        try:
            raw = self.request.recv(2)
            if len(raw) != 2:
                return
            length = struct.unpack("!H", raw)[0]
            query = b""
            while len(query) < length:
                chunk = self.request.recv(length - len(query))
                if not chunk:
                    return
                query += chunk
            resp = handle_dns(query, self.server.cfg)  # type: ignore[attr-defined]
            if resp:
                self.request.sendall(struct.pack("!H", len(resp)) + resp)
        except OSError:
            pass


class DNSUDPServer(socketserver.ThreadingUDPServer):
    allow_reuse_address = True
    daemon_threads = True


class DNSTCPServer(socketserver.ThreadingTCPServer):
    allow_reuse_address = True
    daemon_threads = True


# ---------- HTTP / HTTPS ----------

CTYPES = {
    ".html": "text/html; charset=utf-8",
    ".js": "application/javascript; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".json": "application/json; charset=utf-8",
    ".png": "image/png",
    ".ico": "image/x-icon",
    ".elf": "application/octet-stream",
    ".bin": "application/octet-stream",
}


class SiteHandler(SimpleHTTPRequestHandler):
    server_version = "PS5JailbreakNative/1.0"

    def log_message(self, fmt, *args):
        LOG.debug("http: " + fmt, *args)

    def do_HEAD(self):
        self._serve(False)

    def do_GET(self):
        self._serve(True)

    def _serve(self, send_body: bool) -> None:
        parsed = urlparse(self.path)
        path = unquote(parsed.path or "/")
        if path == "/healthz":
            self.send_response(200)
            self.send_header("Content-Type", "text/plain")
            self.send_header("Content-Length", "3")
            self.end_headers()
            if send_body:
                self.wfile.write(b"ok\n")
            return
        match = re.match(r"^/document/[^/]+/ps5/?$", path)
        if match:
            path = "/index.html"
        else:
            match = re.match(r"^/document/[^/]+/ps5/(.+)$", path)
            if match:
                path = "/" + match.group(1)
        if path.endswith("/"):
            path += "index.html"
        target = (SITE_DIR / path.lstrip("/")).resolve()
        try:
            target.relative_to(SITE_DIR.resolve())
        except ValueError:
            self.send_error(403)
            return
        if not target.is_file():
            self.send_error(404)
            return
        data = target.read_bytes()
        if target.suffix.lower() in (".html", ".js", ".css", ".json"):
            host = self.headers.get("Host") or self.server.server_address[0]
            text = data.decode("utf-8", "replace").replace(
                "https://raw.githubusercontent.com/BreadJS/elnino/main/payloads/",
                f"http://{host}/payloads/",
            )
            data = text.encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", CTYPES.get(target.suffix.lower(), "application/octet-stream"))
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Connection", "close")
        self.end_headers()
        if send_body:
            self.wfile.write(data)


class SiteHTTPServer(ThreadingHTTPServer):
    allow_reuse_address = True
    daemon_threads = True


# ---------- Watcher ----------

def _port_open(ip: str, port: int) -> bool:
    try:
        with socket.create_connection((ip, port), timeout=0.5):
            return True
    except OSError:
        return False


def _helper_running() -> bool:
    try:
        with urllib.request.urlopen("http://127.0.0.1:19113/api/ps5/status", timeout=2.0) as resp:
            return resp.status == 200 and bool(json.loads(resp.read().decode("utf-8")).get("version"))
    except Exception:  # noqa: BLE001
        return False


def _send_payload(ip: str, filename: str) -> None:
    data = (PAYLOAD_DIR / filename).read_bytes()
    with socket.create_connection((ip, 9021), timeout=10) as sock:
        sock.settimeout(2.0)
        sock.sendall(data)
        sock.shutdown(socket.SHUT_WR)
        try:
            while sock.recv(4096):
                pass
        except socket.timeout:
            pass


def _pm_autoload_keys(ps5_ip: str) -> set[str]:
    try:
        url = f"http://{ps5_ip}:8084/get_config"
        with urllib.request.urlopen(url, timeout=2.0) as response:
            cfg = json.loads(response.read().decode("utf-8", "replace"))
    except Exception:  # noqa: BLE001
        return set()
    enabled = cfg.get("AUTOLOAD_ENABLED")
    if not (enabled is True or str(enabled).lower() == "true"):
        return set()
    return {part.strip() for part in str(cfg.get("AUTOLOAD_LIST") or "").split(",") if part.strip() and not part.strip().startswith("!")}


def _pm_autoload_has(keys: set[str], name: str) -> bool:
    return any(key == name or key.endswith("/" + name) for key in keys)


def watcher_loop(ps5_ip: str) -> None:
    if not ps5_ip:
        LOG.warning("watcher: PS5_IP not set; watcher disabled")
        return
    armed = False
    handled = False
    LOG.info("watcher started for %s", ps5_ip)
    while True:
        try:
            has_elf = _port_open(ps5_ip, 9021)
            has_pm = _port_open(ps5_ip, 8084)
            if not has_elf and not has_pm:
                if not armed:
                    LOG.info("watcher: console session closed; armed")
                armed = True
                handled = False
            elif armed and not handled and has_elf and has_pm:
                LOG.info("watcher: fresh session; settling")
                time.sleep(5)
                if not (_port_open(ps5_ip, 9021) and _port_open(ps5_ip, 8084)):
                    continue
                if _helper_running():
                    handled = True
                    LOG.info("watcher: helper already running; skipping")
                    continue
                autoload = _pm_autoload_keys(ps5_ip)
                if autoload:
                    LOG.info("watcher: PM autoload active: %s", ", ".join(sorted(autoload)))
                if _pm_autoload_has(autoload, "kstuff"):
                    handled = True
                    LOG.info("watcher: kstuff is in PM autoload; skipping")
                else:
                    try:
                        _send_payload(ps5_ip, "kstuff.elf")
                        handled = True
                        LOG.info("watcher: kstuff sent")
                    except Exception as exc:  # noqa: BLE001
                        LOG.warning("watcher: kstuff failed: %s", exc)
                        continue
                time.sleep(4)
                if _pm_autoload_has(autoload, "shadowmountplus"):
                    LOG.info("watcher: shadowmountplus is in PM autoload; skipping")
                else:
                    try:
                        _send_payload(ps5_ip, "shadowmountplus.elf")
                        LOG.info("watcher: shadowmountplus sent")
                    except Exception as exc:  # noqa: BLE001
                        LOG.warning("watcher: shadowmountplus failed: %s", exc)
                time.sleep(4)
                if _pm_autoload_has(autoload, "ps5upload"):
                    LOG.info("watcher: ps5upload helper is in PM autoload; skipping")
                elif not _helper_running():
                    try:
                        _send_payload(ps5_ip, "ps5upload.elf")
                        LOG.info("watcher: ps5upload helper sent")
                    except Exception as exc:  # noqa: BLE001
                        LOG.warning("watcher: ps5upload helper failed: %s", exc)
            time.sleep(0.5)
        except Exception as exc:  # noqa: BLE001
            LOG.warning("watcher error: %s", exc)
            time.sleep(2)


# ---------- Engine ----------

def sync_uploader_console(ps5_ip: str) -> None:
    """Keep PS5Upload's saved console profile aligned with native-config."""
    if not ps5_ip:
        return
    web = DATA_DIR / "state" / "web-shared.json"
    try:
        if web.is_file():
            data = json.loads(web.read_text(encoding="utf-8-sig"))
            profiles = data.get("consoles", {}).get("value", {}).get("profiles") or []
            changed = False
            for profile in profiles:
                if profile.get("host") != ps5_ip:
                    profile["host"] = ps5_ip
                    profile["name"] = f"PS5 ({ps5_ip})"
                    changed = True
            if changed:
                web.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
                LOG.info("PS5Upload profile synchronized with %s", ps5_ip)
        for rel in ("ava/consoles", "ava/peers"):
            path = DATA_DIR / rel
            if path.exists():
                path.unlink()
    except Exception as exc:  # noqa: BLE001
        LOG.warning("PS5Upload console sync failed: %s", exc)


class EngineSupervisor:
    def __init__(self, cfg: dict) -> None:
        self.cfg = cfg
        self.proc: subprocess.Popen | None = None

    def start(self) -> None:
        if not ENGINE_BIN.is_file():
            LOG.error("PS5Upload engine missing: %s", ENGINE_BIN)
            return
        sync_uploader_console(str(self.cfg.get("ps5_ip") or ""))
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        (ROOT / "downloads").mkdir(exist_ok=True)
        (ROOT / "pkgs").mkdir(exist_ok=True)
        env = os.environ.copy()
        network = ipaddress.ip_network(f"{self.cfg['server_ip']}/24", strict=False)
        env.update(
            {
                "PS5_ADDR": str(self.cfg.get("ps5_ip") or ""),
                "PS5UPLOAD_ALLOW_IP": f"{network},10.0.0.0/8,172.16.0.0/12,192.168.0.0/16",
                "PS5UPLOAD_PKG_HOST_IP": str(self.cfg["server_ip"]),
                "PS5UPLOAD_PKG_HOST_PORT": "19113",
                "PS5UPLOAD_BROWSE_ROOTS": f"{ROOT / 'pkgs'},{ROOT / 'downloads'}",
                "PS5UPLOAD_DATA_DIR": str(DATA_DIR),
                "PS5UPLOAD_LINK_DOWNLOAD_DIR": str(ROOT / "downloads"),
                "PS5UPLOAD_ENGINE_PORT": "19113",
                "PS5UPLOAD_HTTPS": "0",
            }
        )
        if WEBUI_DIR.is_dir():
            env["PS5UPLOAD_WEBUI_DIR"] = str(WEBUI_DIR)
        out = open(LOG_DIR / "engine.out.log", "ab")
        err = open(LOG_DIR / "engine.err.log", "ab")
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        self.proc = subprocess.Popen(
            [str(ENGINE_BIN)],
            cwd=str(ROOT),
            env=env,
            stdout=out,
            stderr=err,
            creationflags=flags,
        )
        LOG.info("engine started pid=%s", self.proc.pid)

    def stop(self) -> None:
        if self.proc and self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                self.proc.kill()

    def poll(self) -> None:
        if self.proc is not None and self.proc.poll() is not None:
            LOG.warning("engine exited rc=%s; restarting", self.proc.returncode)
            time.sleep(3)
            self.start()


def main() -> int:
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    LOG.info("starting native service root=%s", ROOT)
    cfg = load_config()
    _apply_ca_bundle(cfg)
    server_ip = str(cfg["server_ip"])
    try:
        ipaddress.ip_address(server_ip)
    except ValueError:
        LOG.error("invalid server_ip: %s", server_ip)
        return 1
    try:
        cert, key = ensure_cert(server_ip)
    except Exception as exc:  # noqa: BLE001
        LOG.exception("certificate error: %s", exc)
        return 1

    stop_event = threading.Event()

    def _stop(_signum=None, _frame=None):
        stop_event.set()

    for sig in (getattr(signal, "SIGINT", None), getattr(signal, "SIGTERM", None)):
        if sig is not None:
            try:
                signal.signal(sig, _stop)
            except (ValueError, OSError):
                pass

    # macOS: a non-root user may bind low ports only on the wildcard address.
    bind_ip = "0.0.0.0" if sys.platform == "darwin" else server_ip
    dns_udp = DNSUDPServer((bind_ip, 53), DNSUDPHandler)
    dns_udp.cfg = cfg  # type: ignore[attr-defined]
    dns_tcp = DNSTCPServer((bind_ip, 53), DNSTCPHandler)
    dns_tcp.cfg = cfg  # type: ignore[attr-defined]
    httpd = SiteHTTPServer((bind_ip, 80), SiteHandler)
    https = SiteHTTPServer((bind_ip, 443), SiteHandler)
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    context.load_cert_chain(cert, key)
    https.socket = context.wrap_socket(https.socket, server_side=True)

    for name, srv in (("dns-udp", dns_udp), ("dns-tcp", dns_tcp), ("http", httpd), ("https", https)):
        threading.Thread(target=srv.serve_forever, name=name, daemon=True).start()
        LOG.info("%s listening on %s", name, srv.server_address)

    engine = EngineSupervisor(cfg)
    engine.start()
    threading.Thread(target=watcher_loop, args=(str(cfg.get("ps5_ip") or ""),), name="watcher", daemon=True).start()
    try:
        while not stop_event.is_set():
            engine.poll()
            time.sleep(2)
    except KeyboardInterrupt:
        pass
    finally:
        engine.stop()
        for srv in (dns_udp, dns_tcp, httpd, https):
            try:
                srv.shutdown()
                srv.server_close()
            except Exception:  # noqa: BLE001
                pass
        LOG.info("native service stopped")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
