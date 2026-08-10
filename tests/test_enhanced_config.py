"""Config resolution for the `enhanced:` block."""
import pytest

import enhanced


def test_defaults_when_block_absent():
    cfg = enhanced.resolve_config(None)
    assert cfg['ollama_url'] == 'http://localhost:11434'
    assert cfg['embedding_model'] == 'nomic-embed-text'
    assert cfg['llm_stage']['top_n'] == 25
    assert cfg['jd_fetch']['success_streak'] == 20


def test_empty_block_matches_defaults():
    assert enhanced.resolve_config({}) == enhanced.resolve_config(None)


def test_top_level_override():
    cfg = enhanced.resolve_config({'embedding_model': 'bge-small'})
    assert cfg['embedding_model'] == 'bge-small'
    # Untouched keys still fall back.
    assert cfg['llm_model'] == 'qwen2.5:7b-instruct'


def test_nested_block_merges_per_key():
    """A partial jd_fetch block must not wipe the keys it omits."""
    cfg = enhanced.resolve_config({'jd_fetch': {'timeout': 30.0}})
    assert cfg['jd_fetch']['timeout'] == 30.0
    assert cfg['jd_fetch']['initial_workers_per_ats'] == 4
    assert cfg['jd_fetch']['min_workers_per_ats'] == 1


def test_unknown_top_level_key_rejected():
    with pytest.raises(enhanced.EnhancedConfigError) as exc:
        enhanced.resolve_config({'olama_url': 'http://localhost:11434'})
    assert 'olama_url' in str(exc.value)


def test_unknown_nested_key_rejected():
    with pytest.raises(enhanced.EnhancedConfigError) as exc:
        enhanced.resolve_config({'llm_stage': {'top_percent': 20}})
    assert 'top_percent' in str(exc.value)


def test_non_mapping_block_rejected():
    with pytest.raises(enhanced.EnhancedConfigError):
        enhanced.resolve_config(['nope'])


def test_non_mapping_nested_block_rejected():
    with pytest.raises(enhanced.EnhancedConfigError):
        enhanced.resolve_config({'weights': 0.8})


# ── weights ──────────────────────────────────────────────────────────────

def test_weights_normalized_to_sum_one():
    cfg = enhanced.resolve_config({'weights': {'profile': 4, 'keyword': 1}})
    assert cfg['weights'] == pytest.approx({'profile': 0.8, 'keyword': 0.2})


def test_default_weights_already_sum_to_one():
    cfg = enhanced.resolve_config(None)
    assert cfg['weights']['profile'] + cfg['weights']['keyword'] == pytest.approx(1.0)


def test_keyword_only_weighting_is_legal():
    cfg = enhanced.resolve_config({'weights': {'profile': 0, 'keyword': 1}})
    assert cfg['weights'] == pytest.approx({'profile': 0.0, 'keyword': 1.0})


def test_both_weights_zero_rejected():
    with pytest.raises(enhanced.EnhancedConfigError) as exc:
        enhanced.resolve_config({'weights': {'profile': 0, 'keyword': 0}})
    assert 'nothing to score against' in str(exc.value)


def test_negative_weight_rejected():
    with pytest.raises(enhanced.EnhancedConfigError):
        enhanced.resolve_config({'weights': {'profile': -1, 'keyword': 2}})


def test_non_numeric_weight_rejected():
    with pytest.raises(enhanced.EnhancedConfigError):
        enhanced.resolve_config({'weights': {'profile': 'high', 'keyword': 1}})


# ── llm_stage.top_n ──────────────────────────────────────────────────────

def test_top_n_zero_is_valid_and_means_disabled():
    cfg = enhanced.resolve_config({'llm_stage': {'top_n': 0}})
    assert cfg['llm_stage']['top_n'] == 0


def test_negative_top_n_rejected():
    with pytest.raises(enhanced.EnhancedConfigError) as exc:
        enhanced.resolve_config({'llm_stage': {'top_n': -1}})
    assert 'disable' in str(exc.value)


def test_non_integer_top_n_rejected():
    with pytest.raises(enhanced.EnhancedConfigError):
        enhanced.resolve_config({'llm_stage': {'top_n': 12.5}})


def test_bool_top_n_rejected():
    """bool is an int subclass in Python; `top_n: true` is a config typo."""
    with pytest.raises(enhanced.EnhancedConfigError):
        enhanced.resolve_config({'llm_stage': {'top_n': True}})


def test_resolve_does_not_mutate_input():
    block = {'jd_fetch': {'timeout': 30.0}}
    enhanced.resolve_config(block)
    assert block == {'jd_fetch': {'timeout': 30.0}}
