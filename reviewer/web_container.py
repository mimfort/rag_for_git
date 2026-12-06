"""Жизненный цикл отдельного контейнера веб-панели. Хранилищами управляет reviewer start."""
from __future__ import annotations

import ipaddress
import json
import os
import re
import subprocess
import time
from dataclasses import dataclass
from http.client import HTTPConnection, HTTPException
from importlib.metadata import version
from pathlib import Path
from urllib.parse import urlsplit

from reviewer.compose_lifecycle import COMPOSE_PROJECT
from reviewer.config.settings import Settings

NAME = "rag-reviewer-web"
IMAGE = "ghcr.io/mimfort/rag_for_git/web"
_LABEL = "io.rag-reviewer.managed"
_LABEL_VALUE = "web-panel"
_PORT = "8000/tcp"
_RECREATE = "Для смены версии, порта или клонов выполните reviewer web stop --remove, затем reviewer web install."
# Из inspect нужны только публичные поля. Полный Config.Env может содержать пароли.
_INSPECT = (
    '[{{json .Id}},{{json .Config.Image}},{{json (index .Config.Labels "' + _LABEL + '")}},'
    '{{json .State.Status}},{{json .NetworkSettings.Ports}},{{json .HostConfig.PortBindings}}]'
)


class WebContainerError(RuntimeError):
    """Сообщение для пользователя CLI."""


def _docker(*args: str, env: dict[str, str] | None = None) -> subprocess.CompletedProcess:
    try:
        return subprocess.run(
            ["docker", *args], env={**os.environ, **env} if env is not None else None,
            capture_output=True, text=True, errors="replace", check=False,
        )
    except FileNotFoundError as exc:
        raise WebContainerError("Команда docker не найдена. Установите Docker.") from exc
    except OSError as exc:
        raise WebContainerError("Не удалось запустить Docker CLI.") from exc


def _failure(stderr: str, action: str) -> WebContainerError:
    message = stderr.lower()
    if any(s in message for s in ("cannot connect", "daemon is not running", "error during connect",
                                  "permission denied while trying to connect", "failed to connect")):
        return WebContainerError("Docker Engine недоступен. Проверьте daemon и права доступа.")
    if any(s in message for s in ("port is already allocated", "address already in use",
                                  "ports are not available", "bind for ")):
        return WebContainerError(
            "Docker не смог занять порт. Для новой установки укажите свободный --port "
            "или запустите reviewer web install без --port."
        )
    # Ошибки Docker включают, например, путь неподключённого каталога или ответ GHCR.
    return WebContainerError(f"{action}: {stderr.strip() or 'ошибка Docker'}")


def _require_local_daemon() -> None:
    # Docker отдаёт приоритет DOCKER_CONTEXT перед DOCKER_HOST, затем берёт
    # контекст из docker config. Сам context inspect читает локальные метаданные.
    context = os.environ.get("DOCKER_CONTEXT")
    endpoint = os.environ.get("DOCKER_HOST")
    if context or not endpoint:
        result = _docker("context", "inspect", "--format", '{{(index .Endpoints "docker").Host}}',
                         *([context] if context else []))
        if result.returncode:
            raise _failure(result.stderr, "Не удалось определить Docker context")
        endpoint = result.stdout.strip()
    try:
        address = urlsplit(endpoint)
        if address.scheme == "unix" and not address.netloc:
            return
        if address.scheme == "npipe":
            pipe_server = endpoint.split(":", 1)[1].replace("\\", "/").lstrip("/").split("/", 1)[0]
            if pipe_server.lower() in {".", "localhost"}:
                return
        if address.scheme in {"tcp", "http", "https"} and address.hostname:
            if address.hostname == "localhost" or ipaddress.ip_address(address.hostname).is_loopback:
                return
    except ValueError:
        pass
    raise WebContainerError("Панель требует локального Docker Engine. "
                            "Проверьте выбранный docker context, DOCKER_CONTEXT и DOCKER_HOST.")


def _compose_panel() -> str | None:
    # Версия Compose, имя контейнера и внутренний порт могут отличаться.
    # Метки service/project сохраняют идентичность официального сервиса.
    result = _docker("container", "ls", "--filter", f"label=com.docker.compose.project={COMPOSE_PROJECT}",
                     "--filter", "label=com.docker.compose.service=web", "--format", "{{.ID}} {{.Ports}}")
    if result.returncode:
        raise _failure(result.stderr, "Не удалось проверить сервис панели в Docker Compose")
    if not result.stdout.strip():
        return None
    ports = set(re.findall(r"(?:^|[\s,])(?:127\.0\.0\.1|0\.0\.0\.0):(\d+)->\d+/tcp", result.stdout))
    address = f" — http://127.0.0.1:{ports.pop()}" if len(ports) == 1 else ""
    return (f"Панель уже запущена сервисом web проекта Docker Compose {COMPOSE_PROJECT}{address}. "
            "Для перехода остановите сервис web в его Compose-проекте, затем выполните reviewer web install.")


@dataclass(frozen=True)
class Container:
    id: str
    image: str
    state: str
    port: int | None
    requested_port: int | None

    @property
    def url(self) -> str:
        if self.state != "running" or self.port is None:
            raise WebContainerError("У панели пока нет опубликованного loopback-порта. "
                                    "Проверьте reviewer web status.")
        return f"http://127.0.0.1:{self.port}"


def _port(mapping: dict | None) -> int | None:
    for binding in (mapping or {}).get(_PORT) or []:
        if binding.get("HostIp") == "127.0.0.1" and (value := binding.get("HostPort")):
            return int(value)
    return None


def _inspect(reference: str) -> Container | None:
    response = _docker("container", "inspect", "--format", _INSPECT, reference)
    if response.returncode:
        if "no such container" in response.stderr.lower() or "no such object" in response.stderr.lower():
            return None
        raise _failure(response.stderr, "Не удалось проверить контейнер")
    ident, image, owner, state, ports, bindings = json.loads(response.stdout)
    if owner != _LABEL_VALUE:
        raise WebContainerError(f"Имя {NAME} занято сторонним контейнером. Освободите имя для панели.")
    return Container(ident, image, state, _port(ports), _port(bindings))


def status() -> str:
    _require_local_daemon()
    current = _inspect(NAME)
    if current is None:
        return _compose_panel() or "Панель не установлена. Команда установки — reviewer web install."
    if current.state == "running":
        return f"Панель запущена: {current.url} ({current.image})"
    return f"Состояние контейнера: {current.state}. Образ: {current.image}."


def _wait_for_http(current: Container) -> None:
    # Docker start завершается до импорта приложения и fail-soft проверки Postgres.
    # Читаем только публичную оболочку по локальному порту, без прокси и credentials.
    deadline = time.monotonic() + 45
    while True:
        connection = HTTPConnection("127.0.0.1", current.port, timeout=1)
        try:
            connection.request("GET", "/")
            if connection.getresponse().status == 200:
                return
        except (OSError, HTTPException):
            pass
        finally:
            connection.close()
        if time.monotonic() >= deadline:
            raise WebContainerError(
                f"Контейнер запущен, но {current.url} пока не отвечает. "
                f"Проверьте reviewer web status и docker logs {NAME}."
            )
        time.sleep(0.3)


def install(port: int | None, repo_paths: tuple[Path, ...] = ()) -> str:
    _require_local_daemon()
    if compose_panel := _compose_panel():
        return compose_panel
    image = f"{IMAGE}:{version('rag-reviewer')}"
    current = _inspect(NAME)
    created = False
    if current is None:
        from pydantic import ValidationError

        from reviewer.web_container_env import container_runtime

        try:
            settings = Settings()
        except ValidationError as exc:
            raise WebContainerError("Проверьте параметры конфигурации reviewer перед запуском панели.") from exc
        runtime_args, env = container_runtime(settings, repo_paths)
        env_args = [arg for key in env for arg in ("--env", key)]
        response = _docker(
            "container", "create", "--pull=missing", "--name", NAME,
            "--label", f"{_LABEL}={_LABEL_VALUE}", "--restart", "unless-stopped",
            "--publish", f"127.0.0.1:{port or ''}:8000", *runtime_args, *env_args, image, env=env,
        )
        if response.returncode:
            # Docker создаёт имя атомарно. Успевший раньше параллельный install
            # может ещё находиться в created; проверяем метку и запускаем по его ID.
            current = _inspect(NAME)
            if current is None:
                raise _failure(response.stderr, f"Не удалось получить образ {image} или создать контейнер")
        else:
            current = _inspect(response.stdout.strip())
            if current is None:
                raise WebContainerError("Контейнер был удалён во время установки. Повторите команду.")
            created = True

    if current.image != image:
        raise WebContainerError(f"Существующий контейнер использует {current.image}. {_RECREATE}")
    if port is not None and port != (current.port or current.requested_port):
        raise WebContainerError(f"Существующий контейнер настроен на другой порт. {_RECREATE}")
    if current.state != "running":
        if current.state not in {"created", "exited"}:
            raise WebContainerError(f"Контейнер в состоянии {current.state}. Проверьте reviewer web status.")
        started = _docker("container", "start", current.id)
        if started.returncode:
            if created:
                # Только наш новый ID, без --force. Уже запущенный другим процессом
                # контейнер и прежняя установка при конфликте порта сохраняются.
                _docker("container", "rm", current.id)
            raise _failure(started.stderr, "Не удалось запустить панель")
        current = _inspect(current.id)
        if current is None:
            raise WebContainerError("Контейнер был удалён во время запуска. Повторите команду.")
    url = current.url
    _wait_for_http(current)
    result = f"Веб-панель: {url}"
    if not created and repo_paths:
        result += f"\nИспользуются ранее подключённые клоны. {_RECREATE}"
    return result


def stop(remove: bool = False) -> str:
    _require_local_daemon()
    current = _inspect(NAME)
    if current is None:
        return _compose_panel() or "Контейнер панели отсутствует."
    if current.state not in {"exited", "created"}:
        stopped = _docker("container", "stop", current.id)
        if stopped.returncode:
            raise _failure(stopped.stderr, "Не удалось остановить панель")
    if remove:
        deleted = _docker("container", "rm", current.id)
        if deleted.returncode:
            raise _failure(deleted.stderr, "Не удалось удалить контейнер панели")
        return "Контейнер панели удалён."
    return "Панель остановлена. Повторный запуск — reviewer web install."
