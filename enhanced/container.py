"""Run Ollama in Docker, so `-e` doesn't need a separately started server.

The container is only ever a fallback. If something already answers at
`enhanced.ollama_url` — someone running `ollama serve` natively, a server on
another machine — that is used as-is and Docker is never touched. Managing a
container unconditionally would fight an existing native Ollama for port
11434, and losing that fight is a confusing way to start a run.

Models live in a named Docker volume rather than inside the container, so the
slow first pull survives the container being stopped, removed or recreated.
The container itself is named and reused: a run starts it, and stops it again
on the way out.
"""
import atexit
import json
import subprocess
from dataclasses import dataclass
from urllib.parse import urlparse

from rich.console import Console

from . import EnhancedError

console = Console()

# Ollama's port *inside* the container. The host-side port comes from
# enhanced.ollama_url, so changing that is all it takes to move it.
CONTAINER_PORT = 11434

# Hosts we're willing to manage a container for. Anything else is someone
# else's server and none of our business.
LOCAL_HOSTS = {'localhost', '127.0.0.1', '::1', '0.0.0.0', ''}

DOCKER_TIMEOUT = 60.0


class DockerError(EnhancedError):
    """Docker is missing, not running, or refused a command."""


@dataclass
class ManagedContainer:
    """A container this run is responsible for."""

    name: str
    started_by_us: bool

    def stop(self) -> None:
        """Stop the container, but only if this run is what started it.

        A container that was already up belongs to whoever started it — quite
        possibly another shelf run in another terminal — and stopping it out
        from under them would be rude and confusing.
        """
        if not self.started_by_us:
            return
        result = _docker(['stop', self.name], check=False)
        if result.returncode == 0:
            console.print(f"[dim]Stopped Ollama container {self.name}.[/dim]")
        else:
            console.print(
                f"[yellow]Could not stop container {self.name}: "
                f"{result.stderr.strip()}[/yellow]"
            )


_managed: ManagedContainer | None = None
_atexit_registered = False


def _register(managed: ManagedContainer) -> None:
    """Arrange for `managed` to be stopped when the process exits.

    atexit rather than a try/finally around the pipeline: stopping the
    container is a courtesy, not a correctness requirement, and threading a
    lifetime through every line of main() would be a much larger change than
    the behaviour warrants. atexit still fires on a normal exit, on SystemExit
    and on an unhandled exception, which covers everything short of SIGKILL.
    """
    global _managed, _atexit_registered
    _managed = managed
    if not _atexit_registered:
        atexit.register(stop_managed)
        _atexit_registered = True


def stop_managed() -> None:
    """Stop the container this run started, if any. Safe to call twice."""
    global _managed
    if _managed is not None:
        managed, _managed = _managed, None
        managed.stop()


def _docker(args: list[str], *, check: bool = True, timeout: float = DOCKER_TIMEOUT):
    """Run a `docker` subcommand and capture its output."""
    try:
        result = subprocess.run(
            ['docker', *args],
            capture_output=True,
            text=True,
            timeout=timeout,
        )
    except FileNotFoundError as exc:
        raise DockerError(
            "Enhanced mode needs Docker to run Ollama, and the `docker` command "
            "was not found.\n"
            "  fix: install Docker (https://docs.docker.com/get-docker/), or "
            "start Ollama yourself\n"
            "       (`ollama serve`) — an already-running server is used as-is."
        ) from exc
    except subprocess.TimeoutExpired as exc:
        raise DockerError(
            f"`docker {' '.join(args)}` timed out after {timeout:.0f}s.\n"
            "  fix: check Docker is healthy — `docker ps` should return promptly."
        ) from exc

    if check and result.returncode != 0:
        raise DockerError(
            f"`docker {' '.join(args)}` failed (exit {result.returncode}).\n"
            f"  {result.stderr.strip() or result.stdout.strip()}"
        )
    return result


def require_docker() -> None:
    """Fail early and clearly if the Docker daemon isn't up."""
    result = _docker(['info', '--format', '{{.ServerVersion}}'], check=False, timeout=30.0)
    if result.returncode != 0:
        raise DockerError(
            "Docker is installed but the daemon isn't responding.\n"
            f"  {result.stderr.strip().splitlines()[0] if result.stderr.strip() else ''}\n"
            "  fix: start Docker Desktop (or `sudo systemctl start docker`) and "
            "re-run.\n"
            "       Or start Ollama yourself (`ollama serve`) — an "
            "already-running server is used as-is."
        )


def host_port(ollama_url: str) -> int:
    """Port to publish the container on, taken from `enhanced.ollama_url`.

    Refuses non-local URLs: if Ollama is meant to be somewhere else, spinning
    up a container here would not make that address answer.
    """
    parsed = urlparse(ollama_url)
    hostname = parsed.hostname or ''
    if hostname.lower() not in LOCAL_HOSTS:
        raise DockerError(
            f"`enhanced.ollama_url` points at {hostname}, which isn't this "
            "machine, and nothing is answering there.\n"
            "  fix: start Ollama on that host, point ollama_url at a local "
            "address, or set\n"
            "       `enhanced.docker.enabled: false` to manage it yourself."
        )
    return parsed.port or CONTAINER_PORT


def container_state(name: str) -> str:
    """'running', 'stopped', or 'absent'."""
    result = _docker(['inspect', '-f', '{{.State.Running}}', name], check=False)
    if result.returncode != 0:
        return 'absent'
    return 'running' if result.stdout.strip() == 'true' else 'stopped'


def published_port(name: str) -> int | None:
    """The host port an existing container publishes Ollama on, if any."""
    result = _docker(
        ['inspect', '-f', '{{json .HostConfig.PortBindings}}', name], check=False
    )
    if result.returncode != 0:
        return None
    try:
        bindings = json.loads(result.stdout.strip() or 'null') or {}
        entries = bindings.get(f'{CONTAINER_PORT}/tcp') or []
        return int(entries[0]['HostPort'])
    except (ValueError, KeyError, IndexError, TypeError):
        return None


def _ensure_image(image: str) -> None:
    """Pull the Ollama image if this machine doesn't have it yet."""
    if _docker(['image', 'inspect', image], check=False).returncode == 0:
        return

    console.print(
        f"[yellow]Pulling the {image} image. This is a one-time download of a "
        "few GB and can take a while.[/yellow]"
    )
    # Deliberately uncaptured: docker's own progress output is the point.
    try:
        result = subprocess.run(['docker', 'pull', image])
    except FileNotFoundError as exc:
        raise DockerError("The `docker` command disappeared mid-run.") from exc
    if result.returncode != 0:
        raise DockerError(
            f"Could not pull the {image} image (exit {result.returncode}).\n"
            "  fix: check your network, then retry. `docker pull "
            f"{image}` shows the full error."
        )


def ensure_running(docker_cfg: dict, ollama_url: str) -> ManagedContainer:
    """Make sure an Ollama container is up, creating or starting it as needed.

    Returns the container, registered for shutdown if this run started it.
    """
    name = docker_cfg['container_name']
    port = host_port(ollama_url)

    require_docker()
    state = container_state(name)

    if state != 'absent':
        existing = published_port(name)
        if existing is not None and existing != port:
            raise DockerError(
                f"Container {name} already publishes Ollama on port {existing}, "
                f"but `enhanced.ollama_url` expects {port}.\n"
                f"  fix: `docker rm -f {name}` to recreate it on the new port, "
                "or point ollama_url back at\n"
                f"       http://localhost:{existing}."
            )

    if state == 'running':
        console.print(f"[dim]Reusing running Ollama container {name}.[/dim]")
        return ManagedContainer(name, started_by_us=False)

    if state == 'stopped':
        _docker(['start', name])
        console.print(f"[dim]Started existing Ollama container {name}.[/dim]")
    else:
        _ensure_image(docker_cfg['image'])
        _docker([
            'run', '-d',
            '--name', name,
            '-v', f"{docker_cfg['volume']}:/root/.ollama",
            '-p', f'{port}:{CONTAINER_PORT}',
            *[str(a) for a in docker_cfg.get('extra_args') or []],
            docker_cfg['image'],
        ])
        console.print(
            f"[dim]Started Ollama container {name} "
            f"(models cached in volume {docker_cfg['volume']}).[/dim]"
        )

    managed = ManagedContainer(name, started_by_us=True)
    _register(managed)
    return managed
