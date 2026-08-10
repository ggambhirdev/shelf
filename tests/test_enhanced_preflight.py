"""Preflight: input merging, Ollama model matching, and the run summary."""
import pytest
import requests

import enhanced
from enhanced import container, ollama, preflight
from enhanced.ollama import OllamaError
from enhanced.profile import ProfileInputError

RESUME_TEXT = """Jane Doe - Computer Science, University of Wisconsin-Madison
Systems Engineering Intern, Example Corp, Summer 2025
Built a distributed job scheduler in Go handling 40k tasks per hour.
Reduced tail latency by 60 percent by rewriting the storage layer.
Toy compiler targeting RISC-V, written in Rust with a custom backend.
Distributed key value store with Raft consensus and snapshot recovery.
Go, Rust, Python, C, Kubernetes, PostgreSQL, gRPC, Linux kernel tracing
"""


@pytest.fixture
def cfg():
    return enhanced.resolve_config(None)


@pytest.fixture
def resume(tmp_path):
    path = tmp_path / 'resume.md'
    path.write_text(RESUME_TEXT, encoding='utf-8')
    return path


# ── model name matching ──────────────────────────────────────────────────

def test_untagged_request_matches_latest():
    assert ollama.model_present(['nomic-embed-text:latest'], 'nomic-embed-text')


def test_untagged_request_matches_any_tag():
    assert ollama.model_present(['nomic-embed-text:v1.5'], 'nomic-embed-text')


def test_tagged_request_needs_exact_match():
    """Asking for a specific tag and silently getting another would be worse
    than failing."""
    assert ollama.model_present(['qwen2.5:7b-instruct'], 'qwen2.5:7b-instruct')
    assert not ollama.model_present(['qwen2.5:14b-instruct'], 'qwen2.5:7b-instruct')


def test_prefix_collision_does_not_match():
    assert not ollama.model_present(['nomic-embed-text-v2:latest'], 'nomic-embed-text')


def test_absent_and_empty_cases():
    assert not ollama.model_present([], 'nomic-embed-text')
    assert not ollama.model_present(['nomic-embed-text:latest'], '')


def test_require_model_names_the_pull_command():
    with pytest.raises(OllamaError) as exc:
        ollama.require_model(['other:latest'], 'nomic-embed-text', role='embedding')
    message = str(exc.value)
    assert 'ollama pull nomic-embed-text' in message
    assert 'other:latest' in message      # what *is* available


def test_require_model_passes_when_present():
    ollama.require_model(['nomic-embed-text:latest'], 'nomic-embed-text', role='embedding')


# ── list_models transport handling ───────────────────────────────────────

def test_unreachable_server_explains_how_to_start_it(monkeypatch):
    def boom(*args, **kwargs):
        raise requests.ConnectionError('refused')
    monkeypatch.setattr(requests, 'get', boom)

    with pytest.raises(OllamaError) as exc:
        ollama.list_models('http://localhost:11434')
    assert 'ollama serve' in str(exc.value)


def test_non_200_is_reported(monkeypatch):
    class Resp:
        status_code = 500
    monkeypatch.setattr(requests, 'get', lambda *a, **k: Resp())

    with pytest.raises(OllamaError) as exc:
        ollama.list_models('http://localhost:11434')
    assert '500' in str(exc.value)


def test_models_parsed_from_either_key(monkeypatch):
    class Resp:
        status_code = 200
        def json(self):
            return {'models': [{'name': 'a:latest'}, {'model': 'b:latest'}, {}]}
    monkeypatch.setattr(requests, 'get', lambda *a, **k: Resp())

    assert ollama.list_models('http://localhost:11434') == ['a:latest', 'b:latest']


# ── probing what's on the port ───────────────────────────────────────────

def _get(monkeypatch, resp=None, exc=None):
    def fake(*args, **kwargs):
        if exc is not None:
            raise exc
        return resp
    monkeypatch.setattr(requests, 'get', fake)


class _Resp:
    def __init__(self, status_code=200, payload=None, bad_json=False):
        self.status_code = status_code
        self._payload = payload
        self._bad_json = bad_json

    def json(self):
        if self._bad_json:
            raise ValueError('not json')
        return self._payload


def test_probe_identifies_ollama(monkeypatch):
    _get(monkeypatch, _Resp(200, {'models': [{'name': 'a:latest'}]}))
    assert ollama.probe('http://localhost:11434') == 'ollama'


def test_probe_accepts_an_empty_model_list(monkeypatch):
    """A fresh container has no models pulled yet — still Ollama."""
    _get(monkeypatch, _Resp(200, {'models': []}))
    assert ollama.probe('http://localhost:11434') == 'ollama'


def test_probe_reports_nothing_listening(monkeypatch):
    _get(monkeypatch, exc=requests.ConnectionError('refused'))
    assert ollama.probe('http://localhost:11434') == 'absent'


@pytest.mark.parametrize('resp', [
    _Resp(404),                                  # some other web app
    _Resp(200, bad_json=True),                   # HTML from a dev server
    _Resp(200, {'result': 'ok'}),                # JSON API, wrong shape
    _Resp(200, ['not', 'a', 'dict']),
    _Resp(200, {'models': 'not-a-list'}),
])
def test_probe_reports_a_foreign_service(monkeypatch, resp):
    """Something else on the port must not read as 'nothing is listening'."""
    _get(monkeypatch, resp)
    assert ollama.probe('http://localhost:11434') == 'foreign'


def test_probe_treats_a_silent_socket_as_foreign(monkeypatch):
    _get(monkeypatch, exc=requests.ReadTimeout('no answer'))
    assert ollama.probe('http://localhost:11434') == 'foreign'


def test_foreign_service_is_reported_without_touching_docker(monkeypatch, cfg):
    monkeypatch.setattr(ollama, 'probe', lambda *a, **k: 'foreign')
    monkeypatch.setattr(
        container, 'ensure_running',
        lambda *a, **k: pytest.fail("must not docker run into an occupied port"),
    )

    with pytest.raises(OllamaError) as exc:
        preflight.run(cfg, None)
    message = str(exc.value)
    assert "isn't Ollama" in message
    assert 'ollama_url' in message


# ── input merging ────────────────────────────────────────────────────────

def test_cli_overrides_config(cfg):
    cfg['resume_path'] = 'from-config.pdf'
    resume, extra = preflight.resolve_inputs(cfg, resume_arg='from-cli.pdf')
    assert resume == 'from-cli.pdf'
    assert extra is None


def test_config_used_when_cli_absent(cfg):
    cfg['resume_path'] = 'from-config.pdf'
    cfg['extra_path'] = 'notes.md'
    assert preflight.resolve_inputs(cfg) == ('from-config.pdf', 'notes.md')


def test_empty_config_paths_read_as_unset(cfg):
    assert preflight.resolve_inputs(cfg) == (None, None)


def test_extra_alone_is_legal_when_config_supplies_the_resume(cfg, resume, tmp_path):
    """The extra-needs-a-resume rule applies to the merged result, not the args."""
    extra = tmp_path / 'notes.md'
    extra.write_text('Interested in compilers.', encoding='utf-8')
    cfg['resume_path'] = str(resume)

    prof = preflight.run(cfg, extra_arg=str(extra), check_ollama=False)
    assert prof.mode == 'resume'
    assert prof.extra_path == extra


def test_extra_alone_with_no_config_resume_is_rejected(cfg, tmp_path):
    extra = tmp_path / 'notes.md'
    extra.write_text('Interested in compilers.', encoding='utf-8')
    with pytest.raises(ProfileInputError):
        preflight.run(cfg, extra_arg=str(extra), check_ollama=False)


# ── run() ────────────────────────────────────────────────────────────────

def test_run_falls_back_to_configured_keywords(cfg):
    prof = preflight.run(
        cfg, {'relevant_keywords': ['distributed', 'ai']}, check_ollama=False
    )
    assert prof.mode == 'keyword'
    assert prof.keywords == ('distributed', 'artificial intelligence')


def test_run_uses_default_keywords_when_filters_omitted(cfg):
    prof = preflight.run(cfg, None, check_ollama=False)
    assert prof.mode == 'keyword'
    assert prof.keywords         # filters.DEFAULT_RELEVANT_KEYWORDS


def test_run_rejects_empty_keywords_with_no_resume(cfg):
    with pytest.raises(ProfileInputError) as exc:
        preflight.run(cfg, {'relevant_keywords': []}, check_ollama=False)
    assert 'relevant_keywords' in str(exc.value)


@pytest.fixture
def server(monkeypatch):
    """A reachable Ollama with a controllable model list and recorded pulls."""
    state = {'models': [], 'pulled': []}

    def pull(base_url, model):
        state['pulled'].append(model)
        state['models'].append(f'{model}:latest' if ':' not in model else model)

    monkeypatch.setattr(ollama, 'probe', lambda *a, **k: 'ollama')
    monkeypatch.setattr(ollama, 'list_models', lambda *a, **k: list(state['models']))
    monkeypatch.setattr(ollama, 'pull_model', pull)
    monkeypatch.setattr(
        container, 'ensure_running',
        lambda *a, **k: pytest.fail("Docker should not be used when a server answers"),
    )
    return state


def test_missing_models_are_pulled(cfg, server):
    preflight.run(cfg, None)
    assert server['pulled'] == ['nomic-embed-text', 'qwen2.5:7b-instruct']


def test_present_models_are_not_pulled_again(cfg, server):
    server['models'] = ['nomic-embed-text:latest', 'qwen2.5:7b-instruct']
    preflight.run(cfg, None)
    assert server['pulled'] == []


def test_llm_model_not_pulled_when_stage_two_disabled(server):
    """Downloading several GB for someone who set top_n: 0 to avoid exactly
    that would be the wrong thing to do."""
    cfg = enhanced.resolve_config({'llm_stage': {'top_n': 0}})
    preflight.run(cfg, None)
    assert server['pulled'] == ['nomic-embed-text']


def test_pull_that_does_not_produce_the_model_fails(monkeypatch, cfg, server):
    """A pull reporting success but leaving nothing usable must fail here,
    not halfway through scoring."""
    monkeypatch.setattr(ollama, 'pull_model', lambda *a, **k: None)
    with pytest.raises(OllamaError) as exc:
        preflight.run(cfg, None)
    assert 'nomic-embed-text' in str(exc.value)


def test_container_started_when_nothing_is_listening(monkeypatch, cfg):
    calls = []
    monkeypatch.setattr(ollama, 'probe', lambda *a, **k: 'absent')
    monkeypatch.setattr(
        container, 'ensure_running',
        lambda docker_cfg, url: calls.append((docker_cfg['container_name'], url)),
    )
    monkeypatch.setattr(ollama, 'wait_until_ready', lambda *a, **k: None)
    monkeypatch.setattr(
        ollama, 'list_models',
        lambda *a, **k: ['nomic-embed-text:latest', 'qwen2.5:7b-instruct'],
    )

    preflight.run(cfg, None)
    assert calls == [('shelf-ollama', 'http://localhost:11434')]


def test_docker_disabled_and_nothing_listening(monkeypatch):
    cfg = enhanced.resolve_config({'docker': {'enabled': False}})
    monkeypatch.setattr(ollama, 'probe', lambda *a, **k: 'absent')
    monkeypatch.setattr(
        container, 'ensure_running',
        lambda *a, **k: pytest.fail("Docker is disabled; it must not be used"),
    )

    with pytest.raises(OllamaError) as exc:
        preflight.run(cfg, None)
    assert 'ollama serve' in str(exc.value)
    assert 'docker.enabled' in str(exc.value)


def test_bad_input_fails_before_ollama_is_contacted(monkeypatch, cfg):
    """Local checks run first, so a typo'd path doesn't need a live server."""
    def boom(*args, **kwargs):
        raise AssertionError("Ollama should not be contacted")
    monkeypatch.setattr(ollama, 'probe', boom)
    monkeypatch.setattr(ollama, 'list_models', boom)

    with pytest.raises(ProfileInputError):
        preflight.run(cfg, None, resume_arg='/nonexistent/resume.pdf')


# ── describe() ───────────────────────────────────────────────────────────

def test_describe_resume_mode(cfg, resume, tmp_path):
    extra = tmp_path / 'notes.md'
    extra.write_text('Interested in compilers.', encoding='utf-8')
    prof = preflight.run(cfg, None, str(resume), str(extra), check_ollama=False)

    lines = preflight.describe(prof, cfg)
    assert 'resume mode (resume.md + notes.md)' in lines[0]
    assert 'nomic-embed-text' in lines[0] and 'qwen2.5:7b-instruct' in lines[0]
    assert 'top_n=25' in lines[1]


def test_describe_keyword_mode(cfg):
    prof = preflight.run(cfg, {'relevant_keywords': ['a', 'b', 'c']}, check_ollama=False)
    assert 'keyword mode (3 keywords)' in preflight.describe(prof, cfg)[0]


def test_describe_omits_llm_model_when_disabled(resume):
    cfg = enhanced.resolve_config({'llm_stage': {'top_n': 0}})
    prof = preflight.run(cfg, None, str(resume), check_ollama=False)

    lines = preflight.describe(prof, cfg)
    assert 'qwen2.5:7b-instruct' not in lines[0]
    assert 'disabled' in lines[1]
