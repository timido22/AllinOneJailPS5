#!/usr/bin/env python3
"""Send kstuff, ShadowMountPlus and the PS5Upload helper after a fresh jailbreak.

This runs on the production server (outside the console). Sending payloads from
an external host to elfldr on port 9021 is the path that works reliably on
firmware 14.40; loading kstuff from a PS5-local autoloader/Payload Manager
autoload has been observed to power the console off.

The watcher arms only after both 9021 and 8084 have been seen closed. When a
fresh chain opens both (PM NG is running), it waits a few seconds and sends
kstuff, then ShadowMountPlus, then ps5upload.elf if the helper is not already
running. It does not send PM NG because the autoloader app's handoff starts it.
"""

import json
import os
import socket
import time
import urllib.request

PS5_IP = os.environ.get("PS5_IP", "192.168.100.41")
PAYLOAD_DIR = os.environ.get("PAYLOAD_DIR", "/app/payloads")
PS5UPLOAD_STATUS_URL = os.environ.get(
    "PS5UPLOAD_STATUS_URL", "http://ps5upload:19113/api/ps5/status"
)
WAIT_AFTER_PM_OPEN = float(os.environ.get("WAIT_AFTER_PM_OPEN", "5"))
WAIT_BETWEEN_PAYLOADS = float(os.environ.get("WAIT_BETWEEN_PAYLOADS", "4"))
POLL_INTERVAL = 0.5


def log(message: str) -> None:
    print(time.strftime("%Y-%m-%d %H:%M:%S"), message, flush=True)


def port_open(port: int) -> bool:
    try:
        with socket.create_connection((PS5_IP, port), timeout=0.5):
            return True
    except OSError:
        return False


def pm_autoload_keys() -> set[str]:
    """Return payload keys PM NG will autoload, if its autoload is enabled."""
    try:
        url = f"http://{PS5_IP}:8084/get_config"
        with urllib.request.urlopen(url, timeout=2.0) as response:
            config = json.loads(response.read().decode("utf-8", "replace"))
    except Exception:
        return set()
    enabled = config.get("AUTOLOAD_ENABLED")
    if not (enabled is True or str(enabled).lower() == "true"):
        return set()
    return {part.strip() for part in str(config.get("AUTOLOAD_LIST") or "").split(",") if part.strip() and not part.strip().startswith("!")}


def pm_autoload_has(keys: set[str], name: str) -> bool:
    return any(key == name or key.endswith("/" + name) for key in keys)


def ps5upload_helper_running() -> bool:
    """True when the PS5Upload helper on the PS5 is already answering.

    A helper survives rest mode. If it is already running, the session was
    resumed rather than created by a fresh jailbreak chain; sending kstuff and
    ShadowMountPlus again would only double-load them.
    """
    try:
        with urllib.request.urlopen(PS5UPLOAD_STATUS_URL, timeout=2.0) as response:
            if response.status != 200:
                return False
            data = json.loads(response.read().decode("utf-8"))
            return bool(data.get("version"))
    except Exception:
        return False


def send_payload(port: int, filename: str) -> int:
    path = os.path.join(PAYLOAD_DIR, filename)
    with open(path, "rb") as handle:
        data = handle.read()
    sock = socket.create_connection((PS5_IP, port), timeout=10)
    try:
        sock.settimeout(2.0)
        sock.sendall(data)
        sock.shutdown(socket.SHUT_WR)
        # Drain whatever elfldr/the payload sends back; a quiet timeout is fine.
        try:
            while sock.recv(4096):
                pass
        except socket.timeout:
            pass
    finally:
        sock.close()
    return len(data)


def main() -> None:
    log(f"watcher started for {PS5_IP}; payloads={PAYLOAD_DIR}")
    armed = False
    handled = False

    while True:
        try:
            has_elfldr = port_open(9021)
            has_pm = port_open(8084)

            if not has_elfldr and not has_pm:
                if not armed:
                    log("console session closed; armed")
                armed = True
                handled = False
            elif armed and not handled and has_elfldr and has_pm:
                log("fresh session detected (9021 + 8084); waiting for PM to settle")
                time.sleep(WAIT_AFTER_PM_OPEN)

                if not (port_open(9021) and port_open(8084)):
                    log("session disappeared before payloads were sent")
                    continue

                if ps5upload_helper_running():
                    handled = True
                    log("PS5Upload helper is already running (rest-mode resume); skipping kstuff/ShadowMountPlus")
                    continue

                autoload = pm_autoload_keys()
                if autoload:
                    log("PM autoload active: " + ", ".join(sorted(autoload)))

                if pm_autoload_has(autoload, "kstuff"):
                    handled = True
                    log("kstuff is in PM autoload; watcher skips it")
                else:
                    try:
                        sent = send_payload(9021, "kstuff.elf")
                        handled = True  # never resend kstuff into the same session
                        log(f"kstuff sent ({sent} bytes)")
                    except Exception as exc:
                        log(f"kstuff send failed: {exc}")
                        continue

                time.sleep(WAIT_BETWEEN_PAYLOADS)
                if pm_autoload_has(autoload, "shadowmountplus"):
                    log("ShadowMountPlus is in PM autoload; watcher skips it")
                else:
                    try:
                        sent = send_payload(9021, "shadowmountplus.elf")
                        log(f"shadowmountplus sent ({sent} bytes)")
                    except Exception as exc:
                        log(f"shadowmountplus send failed: {exc}")

                time.sleep(WAIT_BETWEEN_PAYLOADS)
                if pm_autoload_has(autoload, "ps5upload"):
                    log("PS5Upload helper is in PM autoload; watcher skips it")
                elif ps5upload_helper_running():
                    log("PS5Upload helper is already running; skipping helper send")
                else:
                    try:
                        sent = send_payload(9021, "ps5upload.elf")
                        log(f"ps5upload helper sent ({sent} bytes)")
                    except Exception as exc:
                        log(f"ps5upload helper send failed: {exc}")

            time.sleep(POLL_INTERVAL)
        except Exception as exc:
            log(f"watcher error: {exc}")
            time.sleep(2)


if __name__ == "__main__":
    main()
