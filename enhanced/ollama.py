"""Minimal Ollama HTTP client.

Only what preflight needs: list the models the local server has pulled.

Everything here talks to a local server the user runs themselves. No API keys
are used, and nothing leaves the machine.
"""
import json
import time

import requests
from rich.console import Console
from rich.progress import (
    BarColumn,
    DownloadColumn,
    Progress,
    TextColumn,
    TimeRemainingColumn,
    TransferSpeedColumn,
)

from . import EnhancedError

console = Console()

# Short by design: this is a localhost health check, and a hung request here
# would stall the run before it has done anything useful.
DEFAULT_TIMEOUT = 5.0

# A model pull streams progress lines the whole time it runs, so the read
# timeout bounds silence between lines rather than the total download.
PULL_CONNECT_TIMEOUT = 10.0
PULL_READ_TIMEOUT = 120.0

EMBED_TIMEOUT = 180.0
EMBED_BATCH = 32

# nomic-embed-text is trained with task prefixes and measurably degrades
# without them: the query side and the document side are embedded into
# different regions of the space on purpose. Other models don't use this
# convention, and prefixing them would just add noise to every input.
NOMIC_PREFIXES = ('search_query: ', 'search_document: ')
NO_PREFIXES = ('', '')


def task_prefixes(model: str) -> tuple[str, str]:
    """(query_prefix, document_prefix) for `model`."""
    return NOMIC_PREFIXES if (model or '').startswith('nomic-embed') else NO_PREFIXES


class OllamaError(EnhancedError):
    """Ollama is unreachable, unhealthy, or missing a required model."""


def probe(base_url: str, timeout: float = 2.0) -> str:
    """Classify whatever is at `base_url`: 'ollama', 'absent', or 'foreign'.

    Three outcomes rather than a bool, because they need three different
    responses. Nothing listening means we can start a container. A healthy
    Ollama means we use it. But *something else* on the port — a dev server,
    another tool, a stale process — must not be mistaken for either: treating
    it as absent would send us into `docker run` against an occupied port,
    which fails with a port-allocation error that says nothing about the
    actual problem.

    Deliberately non-raising: "nothing is listening" is an expected answer
    here, not a failure.
    """
    try:
        resp = requests.get(f"{base_url.rstrip('/')}/api/tags", timeout=timeout)
    except requests.ReadTimeout:
        # Connected, then went quiet. Something is there, just not answering.
        return 'foreign'
    except requests.ConnectionError:
        # Refused or unroutable, i.e. the port is free.
        return 'absent'
    except requests.RequestException:
        return 'foreign'

    if resp.status_code != 200:
        return 'foreign'
    try:
        data = resp.json()
    except ValueError:
        return 'foreign'
    # Ollama's /api/tags always returns {"models": [...]}. Anything else
    # answering 200 on this path is not Ollama.
    if not isinstance(data, dict) or not isinstance(data.get('models'), list):
        return 'foreign'
    return 'ollama'


def is_reachable(base_url: str, timeout: float = 2.0) -> bool:
    """True if a healthy Ollama — specifically — answers at `base_url`."""
    return probe(base_url, timeout) == 'ollama'


def wait_until_ready(base_url: str, timeout: float = 120.0, interval: float = 1.0) -> None:
    """Poll until Ollama answers, or give up after `timeout` seconds."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if is_reachable(base_url):
            return
        time.sleep(interval)
    raise OllamaError(
        f"Ollama did not become ready at {base_url} within {timeout:.0f}s.\n"
        "  fix: check the container's logs — `docker logs shelf-ollama` — then "
        "retry.\n"
        "       Raise `enhanced.docker.startup_timeout` if the machine is just "
        "slow to start it."
    )


def pull_model(base_url: str, model: str) -> None:
    """Pull `model` into the server at `base_url`, showing live progress.

    Ollama streams NDJSON progress events, which is what makes a multi-GB
    download legible rather than an apparently hung process.
    """
    url = f"{base_url.rstrip('/')}/api/pull"

    try:
        resp = requests.post(
            url,
            json={'model': model, 'stream': True},
            stream=True,
            timeout=(PULL_CONNECT_TIMEOUT, PULL_READ_TIMEOUT),
        )
    except requests.RequestException as exc:
        raise OllamaError(
            f"Could not start the download of `{model}` ({type(exc).__name__}).\n"
            f"  fix: check the server at {base_url}, then retry."
        ) from exc

    if resp.status_code != 200:
        raise OllamaError(
            f"Ollama refused to pull `{model}` (HTTP {resp.status_code}).\n"
            f"  fix: check the model name is right — it must exist in the "
            "Ollama library."
        )

    columns = [
        TextColumn('[progress.description]{task.description}'),
        BarColumn(),
        DownloadColumn(),
        TransferSpeedColumn(),
        TimeRemainingColumn(),
    ]
    with Progress(*columns, console=console, transient=True) as progress:
        task = progress.add_task(f'{model}', total=None)
        for line in resp.iter_lines():
            if not line:
                continue
            try:
                event = json.loads(line)
            except ValueError:
                continue

            if event.get('error'):
                raise OllamaError(
                    f"Ollama failed to pull `{model}`: {event['error']}"
                )

            status = event.get('status', '')
            total, completed = event.get('total'), event.get('completed')
            if total:
                progress.update(
                    task, total=total, completed=completed or 0,
                    description=f'{model} · {status}',
                )
            else:
                progress.update(task, description=f'{model} · {status}')

    console.print(f"[dim]Pulled {model}.[/dim]")


def embed(
    base_url: str,
    model: str,
    texts: list[str],
    *,
    prefix: str = '',
    timeout: float = EMBED_TIMEOUT,
    batch_size: int = EMBED_BATCH,
) -> list[list[float]]:
    """Embed `texts`, returning one vector each, in the same order.

    Batched because a run embeds thousands of chunks and one request per
    chunk spends more time in HTTP round-trips than in the model.
    """
    if not texts:
        return []

    url = f"{base_url.rstrip('/')}/api/embed"
    vectors: list[list[float]] = []

    for start in range(0, len(texts), batch_size):
        batch = [f'{prefix}{t}' for t in texts[start:start + batch_size]]

        try:
            resp = requests.post(
                url, json={'model': model, 'input': batch}, timeout=timeout
            )
        except requests.RequestException as exc:
            raise OllamaError(
                f"Embedding request failed ({type(exc).__name__}).\n"
                f"  fix: check the Ollama server at {base_url} is still up."
            ) from exc

        if resp.status_code != 200:
            detail = resp.text.strip()[:200]
            raise OllamaError(
                f"Ollama returned HTTP {resp.status_code} from /api/embed.\n"
                f"  {detail}\n"
                f"  fix: confirm `{model}` is an embedding model — a chat model "
                "will not work here."
            )

        try:
            payload = resp.json()
        except ValueError as exc:
            raise OllamaError(
                "Ollama returned a non-JSON response from /api/embed."
            ) from exc

        batch_vectors = payload.get('embeddings')
        if not isinstance(batch_vectors, list) or len(batch_vectors) != len(batch):
            raise OllamaError(
                f"Ollama returned {len(batch_vectors or [])} embeddings for "
                f"{len(batch)} inputs.\n"
                "  fix: this usually means an old Ollama without batch /api/embed "
                "support — update it."
            )
        vectors.extend(batch_vectors)

    return vectors


def list_models(base_url: str, timeout: float = DEFAULT_TIMEOUT) -> list[str]:
    """Return the model names available on the Ollama server at `base_url`."""
    url = f"{base_url.rstrip('/')}/api/tags"

    try:
        resp = requests.get(url, timeout=timeout)
    except requests.RequestException as exc:
        raise OllamaError(
            f"Could not reach Ollama at {base_url} ({type(exc).__name__}).\n"
            "  fix: start it with `ollama serve` (or bring up your Ollama "
            "container), then re-run.\n"
            "       If it listens somewhere else, set `enhanced.ollama_url` in "
            "config.yaml."
        ) from exc

    if resp.status_code != 200:
        raise OllamaError(
            f"Ollama at {base_url} returned HTTP {resp.status_code} from /api/tags.\n"
            "  fix: check the server is healthy — `ollama list` should work locally."
        )

    try:
        data = resp.json()
    except ValueError as exc:
        raise OllamaError(
            f"Ollama at {base_url} returned a non-JSON response from /api/tags.\n"
            "  fix: confirm `enhanced.ollama_url` points at an Ollama server and "
            "not something else."
        ) from exc

    names = []
    for entry in data.get('models') or []:
        name = entry.get('name') or entry.get('model')
        if name:
            names.append(name)
    return names


def model_present(available: list[str], wanted: str) -> bool:
    """True if `wanted` is among `available`, tolerating implicit `:latest`.

    Ollama reports pulled models with an explicit tag (`nomic-embed-text:latest`)
    but people write them without one in config. So an untagged request matches
    any tag, while a tagged one (`qwen2.5:7b-instruct`) must match exactly —
    asking for a specific tag and silently getting a different one would be
    worse than failing.
    """
    wanted = (wanted or '').strip()
    if not wanted:
        return False

    names = [a.strip() for a in available]
    if ':' in wanted:
        return wanted in names
    return any(name == wanted or name.startswith(f"{wanted}:") for name in names)


def require_model(available: list[str], wanted: str, *, role: str) -> None:
    """Raise OllamaError naming the pull command if `wanted` isn't available."""
    if model_present(available, wanted):
        return
    listed = ', '.join(sorted(available)) if available else '(none pulled)'
    raise OllamaError(
        f"The {role} model `{wanted}` is not available on this Ollama server.\n"
        f"  available: {listed}\n"
        f"  fix: ollama pull {wanted}"
    )
