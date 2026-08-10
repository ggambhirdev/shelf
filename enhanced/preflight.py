"""Fail fast, before the run spends anything.

A run with `-e` makes hundreds of HTTP requests before it would reach the
scoring stage. Discovering there that the resume is a scan, or that the model
was never pulled, wastes all of it — and worse, trains people to ignore the
tail end of the run. So everything checkable is checked up front.

Checks run local-then-network. The instant, deterministic ones go first so
that a typo'd resume path doesn't need a healthy Ollama to report itself.
"""
from pathlib import Path

from rich.console import Console

import filters

from . import container
from . import ollama
from . import profile as profile_mod
from .profile import Profile

console = Console()


def resolve_inputs(
    enhanced_cfg: dict,
    resume_arg: str | None = None,
    extra_arg: str | None = None,
) -> tuple[str | None, str | None]:
    """Merge CLI paths over config paths. CLI wins; empty config means unset."""
    resume = resume_arg or enhanced_cfg.get('resume_path') or None
    extra = extra_arg or enhanced_cfg.get('extra_path') or None
    return resume, extra


def run(
    enhanced_cfg: dict,
    filters_cfg: dict | None = None,
    resume_arg: str | None = None,
    extra_arg: str | None = None,
    *,
    check_ollama: bool = True,
) -> Profile:
    """Validate every enhanced-mode input. Returns the resolved Profile.

    Raises EnhancedError (any subclass) with a message that names both the
    problem and its fix. `check_ollama=False` is for tests and for anything
    that wants input validation without a running server.
    """
    resume_path, extra_path = resolve_inputs(enhanced_cfg, resume_arg, extra_arg)
    resolved_filters = filters.resolve_filters(filters_cfg)

    # Local: paths, extensions, extraction quality, keyword availability.
    # profile.build() raises with the specific failure and its fix.
    prof = profile_mod.build(
        resume_path=resume_path,
        extra_path=extra_path,
        keywords=resolved_filters['relevant_keywords'],
        expansions=enhanced_cfg.get('keyword_expansions'),
        weights=enhanced_cfg.get('weights'),
    )

    # Network: a reachable Ollama with the models we'll actually use.
    if check_ollama:
        _ensure_server(enhanced_cfg)
        _ensure_models(enhanced_cfg)

    return prof


def _ensure_server(enhanced_cfg: dict) -> None:
    """Make sure something is answering at `ollama_url`.

    An already-running server always wins: starting a container on top of a
    native `ollama serve` would just fight it for the port.
    """
    url = enhanced_cfg['ollama_url']
    state = ollama.probe(url)
    if state == 'ollama':
        return

    if state == 'foreign':
        # Starting a container here would collide with whatever this is and
        # fail with a port-allocation error that explains none of it.
        raise ollama.OllamaError(
            f"Something is listening at {url}, but it isn't Ollama.\n"
            "  fix: stop whatever is using that port, or point "
            "`enhanced.ollama_url` at a free one\n"
            "       (the Docker container is published on whichever port you "
            "set there)."
        )

    docker_cfg = enhanced_cfg['docker']
    if not docker_cfg['enabled']:
        raise ollama.OllamaError(
            f"Nothing is answering at {url}, and `enhanced.docker.enabled` is "
            "false.\n"
            "  fix: start Ollama yourself (`ollama serve`), or set "
            "`enhanced.docker.enabled: true`\n"
            "       to have this run start one in Docker for you."
        )

    container.ensure_running(docker_cfg, url)
    ollama.wait_until_ready(url, timeout=docker_cfg['startup_timeout'])


def _required_models(enhanced_cfg: dict) -> list[tuple[str, str]]:
    """The (model, role) pairs this run actually needs."""
    wanted = [(enhanced_cfg['embedding_model'], 'embedding')]
    # The LLM model is only needed when the LLM stage will run. Downloading
    # several GB for someone who set top_n: 0 to avoid exactly that would be
    # the wrong thing to do.
    if enhanced_cfg['llm_stage']['top_n'] > 0:
        wanted.append((enhanced_cfg['llm_model'], 'LLM'))
    return wanted


def _ensure_models(enhanced_cfg: dict) -> None:
    """Pull whatever's missing, then confirm it actually landed."""
    url = enhanced_cfg['ollama_url']
    available = ollama.list_models(url)
    wanted = _required_models(enhanced_cfg)

    missing = [
        (model, role) for model, role in wanted
        if not ollama.model_present(available, model)
    ]
    if not missing:
        return

    console.print(
        "[yellow]Downloading {} — models are cached, so this only happens "
        "once, but the first one can take several minutes.[/yellow]".format(
            ', '.join(model for model, _ in missing)
        )
    )
    for model, _ in missing:
        ollama.pull_model(url, model)

    # Re-list rather than assume: a pull that reported success but left the
    # model unusable should fail here, not halfway through scoring.
    available = ollama.list_models(url)
    for model, role in wanted:
        ollama.require_model(available, model, role=role)


def describe(prof: Profile, enhanced_cfg: dict) -> list[str]:
    """Two lines summarizing what this run is about to do."""
    top_n = enhanced_cfg['llm_stage']['top_n']

    if prof.uses_resume:
        source = _name(prof.resume_path)
        if prof.extra_path:
            source += f" + {_name(prof.extra_path)}"
        mode = f"resume mode ({source})"
    else:
        mode = f"keyword mode ({len(prof.keywords)} keywords)"

    models = [enhanced_cfg['embedding_model']]
    if top_n > 0:
        models.append(enhanced_cfg['llm_model'])

    lines = [f"Enhanced: {mode} · {' · '.join(models)}"]
    if top_n > 0:
        lines.append(f"Stage 2: top_n={top_n} (up to {top_n} LLM calls)")
    else:
        lines.append("Stage 2: disabled (enhanced.llm_stage.top_n = 0)")
    return lines


def _name(path: Path | None) -> str:
    return path.name if path else '?'
