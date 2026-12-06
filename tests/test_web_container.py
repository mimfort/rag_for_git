"""Жизненный цикл контейнера без обращения к Docker или внешнему реестру."""
from __future__ import annotations

import json
from pathlib import Path
from subprocess import CompletedProcess
from unittest.mock import Mock, call

import pytest
from click.testing import CliRunner

from reviewer import web_container as web
from reviewer.entrypoints.cli import cli

_IMAGE = web.IMAGE + ":1.2.3"
_MISSING = CompletedProcess([], 1, "", "Error response from daemon: No such container: " + web.NAME)
_OK = CompletedProcess([], 0, "abc123\n", "")


def snapshot(state="running", *, port="49999", requested="", owner=web._LABEL_VALUE, image=_IMAGE):
    ports = {"8000/tcp": [{"HostIp": "127.0.0.1", "HostPort": port}]} if state == "running" else {}
    bindings = {"8000/tcp": [{"HostIp": "127.0.0.1", "HostPort": requested}]}
    return CompletedProcess([], 0, json.dumps(["abc123", image, owner, state, ports, bindings]), "")


@pytest.fixture
def docker(monkeypatch):
    docker = Mock()
    monkeypatch.setattr(web, "_docker", docker)
    monkeypatch.setattr(web, "_require_local_daemon", lambda: None)
    monkeypatch.setattr(web, "_compose_panel", lambda: None)
    monkeypatch.setattr(web, "_wait_for_http", Mock())
    monkeypatch.setattr(web, "version", lambda name: "1.2.3")
    return docker


@pytest.fixture
def config(monkeypatch):
    runtime = Mock(return_value=(["--add-host", "host.docker.internal:host-gateway"],
                                 {"NEO4J_PASSWORD": "private-setting"}))
    monkeypatch.setattr("reviewer.web_container_env.container_runtime", runtime)
    return runtime


def test_install_negotiates_port_with_docker_and_passes_secrets_outside_argv(docker, config):
    docker.side_effect = [_MISSING, _OK, snapshot("created"), _OK, snapshot()]
    assert web.install(None, (Path("/work"),)) == "Веб-панель: http://127.0.0.1:49999"

    create = docker.call_args_list[1]
    assert create.args[:5] == ("container", "create", "--pull=missing", "--name", web.NAME)
    assert create.args[-1] == _IMAGE
    assert "127.0.0.1::8000" in create.args
    assert "NEO4J_PASSWORD" in create.args and "private-setting" not in str(create.args)
    assert create.kwargs["env"] == {"NEO4J_PASSWORD": "private-setting"}
    assert config.call_args.args[1] == (Path("/work"),)
    assert docker.call_args_list[3] == call("container", "start", "abc123")


def test_running_install_and_status_are_read_only(docker):
    docker.side_effect = [snapshot(), snapshot()]
    assert web.install(49999).endswith("http://127.0.0.1:49999")
    assert "http://127.0.0.1:49999" in web.status()
    assert all(c.args[:2] == ("container", "inspect") for c in docker.call_args_list)


@pytest.mark.parametrize(("port", "current"),
                         [(50001, snapshot()), (None, snapshot(image=web.IMAGE + ":0.9.9"))])
def test_existing_install_preserved_when_port_or_version_changes(docker, port, current):
    docker.return_value = current
    with pytest.raises(web.WebContainerError, match="stop --remove"):
        web.install(port)
    assert docker.call_count == 1


@pytest.mark.parametrize("command", [lambda: web.install(None), lambda: web.stop(True), web.status])
def test_foreign_container_never_mutated(docker, command):
    docker.return_value = snapshot(owner=None)
    with pytest.raises(web.WebContainerError, match="сторонним"):
        command()
    assert docker.call_count == 1


def test_reuses_stopped_by_id_and_reads_actual_new_port(docker):
    docker.side_effect = [snapshot("exited"), _OK, snapshot(port="49998")]
    assert "127.0.0.1:49998" in web.install(None)
    assert docker.call_args_list[1] == call("container", "start", "abc123")


def test_racing_install_accepts_existing_winner(docker, config):
    docker.side_effect = [_MISSING, CompletedProcess([], 1, "", "container name in use"), snapshot()]
    assert web.install(None).endswith("127.0.0.1:49999")
    assert docker.call_count == 3


def test_port_conflict_removes_only_new_stopped_container(docker, config):
    refused = CompletedProcess([], 1, "", "bind: address already in use")
    docker.side_effect = [_MISSING, _OK, snapshot("created", requested="50000"), refused, _OK]
    with pytest.raises(web.WebContainerError, match="занять порт"):
        web.install(50000)
    assert "127.0.0.1:50000:8000" in docker.call_args_list[1].args
    assert docker.call_args_list[-1] == call("container", "rm", "abc123")

    docker.reset_mock()
    docker.side_effect = [snapshot("exited", requested="50000"), refused]
    with pytest.raises(web.WebContainerError, match="занять порт"):
        web.install(50000)
    assert docker.call_count == 2


def test_stop_remove_targets_checked_id_only(docker):
    docker.side_effect = [snapshot(), _OK, _OK]
    assert web.stop(remove=True) == "Контейнер панели удалён."
    assert docker.call_args_list[-2:] == [call("container", "stop", "abc123"),
                                         call("container", "rm", "abc123")]


def test_cli_validates_port_and_propagates_docker_error(docker):
    invalid = CliRunner().invoke(cli, ["web", "install", "--port", "0"])
    assert invalid.exit_code == 2 and "--port" in invalid.output
    docker.assert_not_called()
    docker.return_value = CompletedProcess([], 1, "", "Cannot connect to the Docker daemon")
    result = CliRunner().invoke(cli, ["web", "install"])
    assert result.exit_code == 1 and "Docker Engine недоступен" in result.output


def test_install_http_probe_tolerates_process_startup(monkeypatch):
    refused, ready = Mock(), Mock()
    refused.getresponse.side_effect = ConnectionResetError()
    ready.getresponse.return_value.status = 200
    connect = Mock(side_effect=[refused, ready])
    monkeypatch.setattr(web, "HTTPConnection", connect)
    monkeypatch.setattr(web.time, "sleep", Mock())
    current = web.Container("id", _IMAGE, "running", 54001, None)
    web._wait_for_http(current)
    assert connect.call_args_list == [call("127.0.0.1", 54001, timeout=1)] * 2
    refused.close.assert_called_once()
    ready.close.assert_called_once()


def test_http_readiness_timeout_keeps_container_and_names_diagnostics(monkeypatch):
    connection = Mock()
    connection.request.side_effect = ConnectionRefusedError()
    monkeypatch.setattr(web, "HTTPConnection", Mock(return_value=connection))
    monkeypatch.setattr(web.time, "monotonic", Mock(side_effect=[0, 60]))
    with pytest.raises(web.WebContainerError, match="docker logs"):
        web._wait_for_http(web.Container("id", _IMAGE, "running", 54002, None))

@pytest.mark.parametrize(("published", "url"), [
    ("127.0.0.1:38003->18080/tcp, 8000/tcp", "http://127.0.0.1:38003"),
    ("0.0.0.0:49101->8000/tcp, [::]:49101->8000/tcp", "http://127.0.0.1:49101"),
    ("", None), ("10.0.0.0:8080->8000/tcp", None),
])
def test_compose_service_prevents_second_install(monkeypatch, published, url):
    monkeypatch.delenv("DOCKER_CONTEXT", raising=False)
    monkeypatch.setenv("DOCKER_HOST", "unix:///var/run/docker.sock")
    docker = Mock(return_value=CompletedProcess([], 0, "compose-id " + published + "\n", ""))
    monkeypatch.setattr(web, "_docker", docker)
    message = web.install(None)
    assert "Docker Compose" in message and "остановите сервис web" in message
    assert (url in message) if url else ("http://" not in message)
    docker.assert_called_once()
    args = docker.call_args.args
    assert args[:2] == ("container", "ls")
    assert "label=com.docker.compose.project=rag-reviewer" in args
    assert "label=com.docker.compose.service=web" in args


@pytest.mark.parametrize("endpoint", [
    "unix:///Users/dev/.docker/run/docker.sock", "npipe:////./pipe/dockerDesktopLinuxEngine",
    "tcp://localhost:2375", "tcp://127.0.0.2:2375", "tcp://[::1]:2376",
])
def test_explicit_local_endpoint(monkeypatch, endpoint):
    monkeypatch.delenv("DOCKER_CONTEXT", raising=False)
    monkeypatch.setenv("DOCKER_HOST", endpoint)
    docker = Mock()
    monkeypatch.setattr(web, "_docker", docker)
    web._require_local_daemon()
    docker.assert_not_called()


@pytest.mark.parametrize("endpoint", ["ssh://operator@remote", "tcp://10.2.3.4:2376",
                                     "npipe:////other-host/pipe/docker_engine"])
def test_remote_host_fails_before_docker_or_credentials(monkeypatch, endpoint):
    monkeypatch.delenv("DOCKER_CONTEXT", raising=False)
    monkeypatch.setenv("DOCKER_HOST", endpoint)
    docker = Mock()
    monkeypatch.setattr(web, "_docker", docker)
    with pytest.raises(web.WebContainerError, match="локального Docker Engine"):
        web.install(None)
    docker.assert_not_called()


def test_explicit_context_overrides_host_and_active_context_is_checked(monkeypatch):
    docker = Mock(return_value=CompletedProcess([], 0, "unix:///var/run/docker.sock\n", ""))
    monkeypatch.setattr(web, "_docker", docker)
    monkeypatch.setenv("DOCKER_HOST", "ssh://remote")
    monkeypatch.setenv("DOCKER_CONTEXT", "desktop-linux")
    web._require_local_daemon()
    assert docker.call_args.args[-1] == "desktop-linux"

    docker.return_value = CompletedProcess([], 0, "ssh://remote\n", "")
    monkeypatch.setenv("DOCKER_HOST", "unix:///var/run/docker.sock")
    with pytest.raises(web.WebContainerError):
        web.install(None)
    assert docker.call_args.args[-1] == "desktop-linux"
    monkeypatch.delenv("DOCKER_HOST")
    monkeypatch.delenv("DOCKER_CONTEXT")
    with pytest.raises(web.WebContainerError):
        web.install(None)
    assert docker.call_count == 3 and all(c.args[:2] == ("context", "inspect") for c in docker.call_args_list)
