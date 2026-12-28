from __future__ import annotations

import json
import os
import posixpath
import shlex
from dataclasses import dataclass
from pathlib import Path


REMOTE_CONFIG_FILE = "remote.json"
REMOTE_APP_FILES = [
    "Dockerfile.user",
    "docker-compose.user.yml",
    ".dockerignore",
    "components.json",
    "local_patches.json",
]
REMOTE_APP_DIRS = ["docker", "dns", "licenses", "patches", "scripts", "web"]


@dataclass
class RemoteConfig:
    host: str
    port: int = 22
    user: str = "root"
    password: str = ""
    key_path: str = ""
    remote_dir: str = "/root/ps5-jailbreak"


def load_remote_config(root: Path) -> RemoteConfig:
    p = root / REMOTE_CONFIG_FILE
    data: dict = {}
    if p.is_file():
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            data = {}
    return RemoteConfig(
        host=str(data.get("host") or ""),
        port=int(data.get("port") or 22),
        user=str(data.get("user") or "root"),
        password="",
        key_path=str(data.get("key_path") or ""),
        remote_dir=str(data.get("remote_dir") or "/root/ps5-jailbreak"),
    )


def save_remote_config(root: Path, cfg: RemoteConfig) -> None:
    (root / REMOTE_CONFIG_FILE).write_text(
        json.dumps(
            {
                "host": cfg.host,
                "port": cfg.port,
                "user": cfg.user,
                "key_path": cfg.key_path,
                "remote_dir": cfg.remote_dir,
            },
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )


class RemoteBackend:
    def __init__(self, cfg: RemoteConfig) -> None:
        self.cfg = cfg
        self.client = None
        self.sftp = None

    def connect(self) -> None:
        import paramiko

        if not self.cfg.host:
            raise RuntimeError("Не указан SSH-хост удалённого сервера.")
        if not self.cfg.key_path and not self.cfg.password:
            raise RuntimeError("Укажите SSH-пароль или путь к приватному ключу.")
        kwargs: dict = {
            "hostname": self.cfg.host,
            "port": self.cfg.port,
            "username": self.cfg.user,
            "timeout": 20,
            "banner_timeout": 20,
            "auth_timeout": 20,
            "look_for_keys": False,
            "allow_agent": False,
        }
        if self.cfg.key_path:
            kwargs["key_filename"] = os.path.expanduser(self.cfg.key_path)
        else:
            kwargs["password"] = self.cfg.password
        client = paramiko.SSHClient()
        client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
        client.connect(**kwargs)
        self.client = client
        self.sftp = client.open_sftp()
        self._run("mkdir -p " + shlex.quote(self.cfg.remote_dir))

    def close(self) -> None:
        try:
            if self.sftp:
                self.sftp.close()
        except Exception:  # noqa: BLE001
            pass
        try:
            if self.client:
                self.client.close()
        except Exception:  # noqa: BLE001
            pass
        self.sftp = None
        self.client = None

    def remote_path(self, rel: str) -> str:
        return posixpath.join(self.cfg.remote_dir, rel.replace("\\", "/"))

    def _run(self, command: str, timeout: int = 300) -> tuple[int, str]:
        if not self.client:
            raise RuntimeError("SSH-соединение не установлено.")
        _stdin, stdout, stderr = self.client.exec_command(command, timeout=timeout)
        out = stdout.read().decode("utf-8", errors="replace")
        err = stderr.read().decode("utf-8", errors="replace")
        rc = stdout.channel.recv_exit_status()
        return rc, (out + err).strip()

    def docker_ready(self) -> tuple[bool, str]:
        rc, out = self._run("docker version --format '{{.Server.Version}}'")
        if rc != 0:
            return False, f"Удалённый Docker недоступен: {out}"
        rc2, out2 = self._run("docker compose version")
        if rc2 != 0:
            return False, f"Удалённый Docker Compose недоступен: {out2}"
        return True, f"Удалённый Docker {out} / {out2}"

    def ensure_dir(self, rel: str) -> None:
        rc, out = self._run("mkdir -p " + shlex.quote(self.remote_path(rel)))
        if rc != 0:
            raise RuntimeError(f"Не удалось создать каталог {rel}: {out}")

    def upload_file(self, local: Path, rel: str) -> None:
        self.ensure_dir(posixpath.dirname(rel))
        self.sftp.put(str(local), self.remote_path(rel))

    def upload_app(self, project: Path) -> None:
        self.ensure_dir("downloads")
        self.ensure_dir("pkgs")
        for name in REMOTE_APP_FILES:
            p = project / name
            if p.is_file():
                self.upload_file(p, name)
        for dirname in REMOTE_APP_DIRS:
            base = project / dirname
            if not base.is_dir():
                continue
            for p in sorted(base.rglob("*")):
                if not p.is_file():
                    continue
                rel = p.relative_to(project).as_posix()
                if any(part in {".git", "__pycache__"} for part in p.parts):
                    continue
                self.upload_file(p, rel)

    def write_text(self, rel: str, text: str) -> None:
        self.ensure_dir(posixpath.dirname(rel))
        with self.sftp.open(self.remote_path(rel), "w") as fh:
            fh.write(text.encode("utf-8"))

    def read_text(self, rel: str) -> str:
        with self.sftp.open(self.remote_path(rel), "r") as fh:
            return fh.read().decode("utf-8", errors="replace")

    def exists(self, rel: str) -> bool:
        try:
            self.sftp.stat(self.remote_path(rel))
            return True
        except OSError:
            return False

    def remove_file(self, rel: str) -> None:
        try:
            self.sftp.remove(self.remote_path(rel))
        except OSError:
            pass

    def install_docker(self, timeout: int = 900) -> tuple[bool, str]:
        ok, msg = self.docker_ready()
        if ok:
            return True, msg
        uid_rc, uid_out = self._run("id -u")
        if uid_rc != 0 or uid_out.strip() != "0":
            return False, "Автоустановка Docker поддерживается только для root. Войдите как root или установите Docker вручную."
        pm_rc, pm_out = self._run("command -v apt-get || command -v dnf || command -v pacman")
        if pm_rc != 0 or not pm_out.strip():
            return False, "Не удалось определить пакетный менеджер (apt/dnf/pacman) для установки Docker."
        pm_path = pm_out.strip().splitlines()[-1]
        if "pacman" in pm_path:
            # get.docker.com does not cover Arch; use its packages directly.
            rc, out = self._run("pacman -Sy --noconfirm docker docker-compose", timeout=timeout)
            if rc != 0:
                return False, f"Установка Docker через pacman не удалась: {out[-1200:]}"
        else:
            if "apt-get" in pm_path:
                prereq = "apt-get update -qq && apt-get install -y ca-certificates curl"
            else:
                prereq = "dnf install -y curl ca-certificates"
            rc, out = self._run("sh -c " + shlex.quote(prereq), timeout=300)
            if rc != 0:
                return False, f"Не удалось установить curl/ca-certificates: {out[-1000:]}"
            rc, out = self._run(
                "sh -c " + shlex.quote("curl -fsSL https://get.docker.com | sh"),
                timeout=timeout,
            )
            if rc != 0:
                return False, f"Установка Docker не удалась: {out[-1200:]}"
        rc, out = self._run("systemctl enable --now docker", timeout=120)
        if rc != 0:
            self._run("service docker start", timeout=120)
        # Some hosts without IPv6 routing make Docker Hub connections fail
        # with "network is unreachable"; prefer the libc resolver (IPv4-first).
        self._run("mkdir -p /etc/systemd/system/docker.service.d", timeout=30)
        self._run(
            "sh -c "
            + shlex.quote(
                "printf '%s\\n' '[Service]' 'Environment=\"GODEBUG=netdns=cgo\"' "
                "> /etc/systemd/system/docker.service.d/ps5-jailbreak-netns.conf"
            ),
            timeout=30,
        )
        self._run("systemctl daemon-reload", timeout=60)
        self._run("systemctl restart docker", timeout=120)
        ok, msg = self.docker_ready()
        if not ok:
            return False, f"Docker установлен, но проверка не прошла: {msg}"
        return True, msg

    def ensure_base_image(self, timeout: int = 300) -> tuple[bool, str]:
        """Make nginx:alpine available locally before BuildKit resolves it."""
        rc, _out = self._run("docker image inspect nginx:alpine >/dev/null 2>&1")
        if rc == 0:
            return True, "nginx:alpine уже загружен"
        last = ""
        for _ in range(2):
            rc, last = self._run("docker pull nginx:alpine", timeout=timeout)
            if rc == 0:
                return True, "nginx:alpine загружен"
        return False, last

    def compose_up(self, build: bool = True, service: str = "") -> tuple[int, str]:
        cmd = "cd " + shlex.quote(self.cfg.remote_dir) + " && docker compose -p ps5-jailbreak -f docker-compose.user.yml up -d"
        if build:
            cmd += " --build"
        if service:
            cmd += " " + shlex.quote(service)
        return self._run(cmd, timeout=900)

    def compose_logs(self, tail: int = 200) -> tuple[int, str]:
        cmd = (
            "cd "
            + shlex.quote(self.cfg.remote_dir)
            + " && docker compose -p ps5-jailbreak -f docker-compose.user.yml logs --tail "
            + str(int(tail))
        )
        return self._run(cmd, timeout=180)

    def compose_down(self, volumes: bool = False, orphans: bool = False) -> tuple[int, str]:
        cmd = "cd " + shlex.quote(self.cfg.remote_dir) + " && docker compose -p ps5-jailbreak -f docker-compose.user.yml down"
        if volumes:
            cmd += " -v"
        if orphans:
            cmd += " --remove-orphans"
        return self._run(cmd, timeout=300)

    def remove_app_image(self) -> tuple[int, str]:
        return self._run("docker image rm ps5-jailbreak-elnino:local", timeout=60)
