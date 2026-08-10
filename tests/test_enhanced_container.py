"""Docker container lifecycle for the bundled Ollama.

Every test here fakes `subprocess.run`: the point is that the right commands
are built and the right errors are raised, and requiring a live Docker daemon
to check that would make the suite untestable on CI.
"""
import subprocess

import pytest

from enhanced import container
from enhanced.container import DockerError

DEFAULT_CFG = {
    'enabled': True,
    'image': 'ollama/ollama',
    'container_name': 'shelf-ollama',
    'volume': 'shelf-ollama-models',
    'startup_timeout': 120.0,
    'extra_args': [],
}


class FakeProc:
    def __init__(self, returncode=0, stdout='', stderr=''):
        self.returncode = returncode
        self.stdout = stdout
        self.stderr = stderr


@pytest.fixture
def docker(monkeypatch):
    """Record docker invocations and script their replies."""
    calls = []
    replies = {}

    def fake_run(cmd, **kwargs):
        calls.append(list(cmd))
        for prefix, reply in replies.items():
            if list(cmd)[:len(prefix)] == list(prefix):
                return reply
        return FakeProc(0)

    monkeypatch.setattr(subprocess, 'run', fake_run)
    monkeypatch.setattr(container, '_managed', None)
    return type('D', (), {'calls': calls, 'replies': replies})()


def _args(calls, *prefix):
    """The first recorded call starting with `prefix`."""
    for cmd in calls:
        if cmd[:len(prefix)] == list(prefix):
            return cmd
    return None


# ── daemon availability ──────────────────────────────────────────────────

def test_missing_docker_binary(monkeypatch):
    def boom(*a, **k):
        raise FileNotFoundError()
    monkeypatch.setattr(subprocess, 'run', boom)

    with pytest.raises(DockerError) as exc:
        container.require_docker()
    message = str(exc.value)
    assert 'not found' in message
    assert 'ollama serve' in message      # the way out without Docker


def test_daemon_not_running(docker):
    docker.replies[('docker', 'info')] = FakeProc(1, stderr='Cannot connect to the Docker daemon')
    with pytest.raises(DockerError) as exc:
        container.require_docker()
    message = str(exc.value)
    assert 'daemon' in message
    assert 'Docker Desktop' in message


def test_daemon_running(docker):
    docker.replies[('docker', 'info')] = FakeProc(0, stdout='27.0.3')
    container.require_docker()


def test_docker_command_timeout(monkeypatch):
    def boom(*a, **k):
        raise subprocess.TimeoutExpired(cmd='docker info', timeout=30)
    monkeypatch.setattr(subprocess, 'run', boom)

    with pytest.raises(DockerError) as exc:
        container.require_docker()
    assert 'timed out' in str(exc.value)


# ── port derivation ──────────────────────────────────────────────────────

@pytest.mark.parametrize('url,expected', [
    ('http://localhost:11434', 11434),
    ('http://127.0.0.1:11500', 11500),
    ('http://localhost', 11434),
])
def test_host_port_from_url(url, expected):
    assert container.host_port(url) == expected


def test_remote_url_refuses_to_start_a_container():
    """Starting a container here would not make another machine answer."""
    with pytest.raises(DockerError) as exc:
        container.host_port('http://gpu-box.local:11434')
    assert 'gpu-box.local' in str(exc.value)
    assert 'docker.enabled' in str(exc.value)


# ── container states ─────────────────────────────────────────────────────

def test_absent_container_is_created(docker):
    docker.replies[('docker', 'inspect', '-f', '{{.State.Running}}')] = FakeProc(1)
    docker.replies[('docker', 'image', 'inspect')] = FakeProc(0)

    managed = container.ensure_running(DEFAULT_CFG, 'http://localhost:11434')

    run = _args(docker.calls, 'docker', 'run')
    assert run is not None
    assert '-d' in run
    assert '--name' in run and 'shelf-ollama' in run
    assert '-v' in run and 'shelf-ollama-models:/root/.ollama' in run
    assert '-p' in run and '11434:11434' in run
    assert run[-1] == 'ollama/ollama'
    assert managed.started_by_us is True


def test_stopped_container_is_started_not_recreated(docker):
    docker.replies[('docker', 'inspect', '-f', '{{.State.Running}}')] = FakeProc(0, stdout='false')
    docker.replies[('docker', 'inspect', '-f', '{{json .HostConfig.PortBindings}}')] = FakeProc(
        0, stdout='{"11434/tcp":[{"HostIp":"","HostPort":"11434"}]}'
    )

    managed = container.ensure_running(DEFAULT_CFG, 'http://localhost:11434')

    assert _args(docker.calls, 'docker', 'start') == ['docker', 'start', 'shelf-ollama']
    assert _args(docker.calls, 'docker', 'run') is None
    assert managed.started_by_us is True


def test_running_container_is_reused_and_left_alone(docker):
    docker.replies[('docker', 'inspect', '-f', '{{.State.Running}}')] = FakeProc(0, stdout='true')
    docker.replies[('docker', 'inspect', '-f', '{{json .HostConfig.PortBindings}}')] = FakeProc(
        0, stdout='{"11434/tcp":[{"HostIp":"","HostPort":"11434"}]}'
    )

    managed = container.ensure_running(DEFAULT_CFG, 'http://localhost:11434')

    assert _args(docker.calls, 'docker', 'start') is None
    assert _args(docker.calls, 'docker', 'run') is None
    # We didn't start it, so it isn't ours to stop.
    assert managed.started_by_us is False


def test_port_mismatch_with_existing_container_is_reported(docker):
    docker.replies[('docker', 'inspect', '-f', '{{.State.Running}}')] = FakeProc(0, stdout='false')
    docker.replies[('docker', 'inspect', '-f', '{{json .HostConfig.PortBindings}}')] = FakeProc(
        0, stdout='{"11434/tcp":[{"HostIp":"","HostPort":"11434"}]}'
    )

    with pytest.raises(DockerError) as exc:
        container.ensure_running(DEFAULT_CFG, 'http://localhost:11500')
    message = str(exc.value)
    assert 'docker rm -f shelf-ollama' in message
    assert '11434' in message and '11500' in message


def test_extra_args_are_passed_to_docker_run(docker):
    docker.replies[('docker', 'inspect', '-f', '{{.State.Running}}')] = FakeProc(1)
    docker.replies[('docker', 'image', 'inspect')] = FakeProc(0)
    cfg = dict(DEFAULT_CFG, extra_args=['--gpus', 'all'])

    container.ensure_running(cfg, 'http://localhost:11434')

    run = _args(docker.calls, 'docker', 'run')
    assert '--gpus' in run and 'all' in run
    # Flags must land before the image, or docker treats them as the command.
    assert run.index('--gpus') < run.index('ollama/ollama')


def test_missing_image_is_pulled_first(docker):
    docker.replies[('docker', 'inspect', '-f', '{{.State.Running}}')] = FakeProc(1)
    docker.replies[('docker', 'image', 'inspect')] = FakeProc(1)

    container.ensure_running(DEFAULT_CFG, 'http://localhost:11434')

    calls = [' '.join(c) for c in docker.calls]
    pull = next(i for i, c in enumerate(calls) if c.startswith('docker pull'))
    run = next(i for i, c in enumerate(calls) if c.startswith('docker run'))
    assert pull < run


def test_present_image_is_not_pulled(docker):
    docker.replies[('docker', 'inspect', '-f', '{{.State.Running}}')] = FakeProc(1)
    docker.replies[('docker', 'image', 'inspect')] = FakeProc(0)

    container.ensure_running(DEFAULT_CFG, 'http://localhost:11434')

    assert _args(docker.calls, 'docker', 'pull') is None


def test_failed_run_reports_stderr(docker):
    docker.replies[('docker', 'inspect', '-f', '{{.State.Running}}')] = FakeProc(1)
    docker.replies[('docker', 'image', 'inspect')] = FakeProc(0)
    docker.replies[('docker', 'run')] = FakeProc(125, stderr='port is already allocated')

    with pytest.raises(DockerError) as exc:
        container.ensure_running(DEFAULT_CFG, 'http://localhost:11434')
    assert 'already allocated' in str(exc.value)


# ── teardown ─────────────────────────────────────────────────────────────

def test_stop_managed_stops_a_container_we_started(docker):
    docker.replies[('docker', 'inspect', '-f', '{{.State.Running}}')] = FakeProc(1)
    docker.replies[('docker', 'image', 'inspect')] = FakeProc(0)
    container.ensure_running(DEFAULT_CFG, 'http://localhost:11434')

    container.stop_managed()
    assert _args(docker.calls, 'docker', 'stop') == ['docker', 'stop', 'shelf-ollama']


def test_stop_managed_is_idempotent(docker):
    docker.replies[('docker', 'inspect', '-f', '{{.State.Running}}')] = FakeProc(1)
    docker.replies[('docker', 'image', 'inspect')] = FakeProc(0)
    container.ensure_running(DEFAULT_CFG, 'http://localhost:11434')

    container.stop_managed()
    container.stop_managed()
    assert len([c for c in docker.calls if c[:2] == ['docker', 'stop']]) == 1


def test_container_we_did_not_start_is_not_stopped(docker):
    managed = container.ManagedContainer('shelf-ollama', started_by_us=False)
    managed.stop()
    assert _args(docker.calls, 'docker', 'stop') is None


def test_stop_managed_with_nothing_running_is_a_no_op(docker):
    container.stop_managed()
    assert docker.calls == []
