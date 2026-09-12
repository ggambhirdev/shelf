"""Similarity maths, chunking, caching and ranking.

No server anywhere: the arithmetic that decides a posting's rank is separated
from anything that talks to a model precisely so it can be pinned down here.
"""
import math

import pytest

import enhanced
from enhanced import cache as cache_mod
from enhanced import ollama, score
from enhanced import reference as reference_mod
from enhanced.profile import Profile
from enhanced.text import chunk, role_text, sections

KEYWORD_WEIGHTS = {'profile': 0.0, 'keyword': 1.0}


def make_profile(keywords=('distributed', 'systems'), text='', mode='keyword'):
    return Profile(
        mode=mode, text=text, keywords=tuple(keywords), weights=KEYWORD_WEIGHTS
    )


# ── cosine ───────────────────────────────────────────────────────────────

def test_identical_vectors_score_one():
    assert score.cosine([1.0, 2.0, 3.0], [1.0, 2.0, 3.0]) == pytest.approx(1.0)


def test_orthogonal_vectors_score_zero():
    assert score.cosine([1.0, 0.0], [0.0, 1.0]) == pytest.approx(0.0)


def test_opposite_vectors_score_minus_one():
    assert score.cosine([1.0, 0.0], [-1.0, 0.0]) == pytest.approx(-1.0)


def test_magnitude_does_not_matter():
    assert score.cosine([1.0, 1.0], [5.0, 5.0]) == pytest.approx(1.0)


def test_degenerate_vectors_are_zero_not_an_error():
    assert score.cosine([], [1.0]) == 0.0
    assert score.cosine([0.0, 0.0], [1.0, 1.0]) == 0.0
    assert score.cosine([1.0, 2.0], [1.0]) == 0.0        # mismatched lengths


# ── aggregation ──────────────────────────────────────────────────────────

def test_top_k_mean_uses_only_the_best():
    assert score.top_k_mean([0.9, 0.8, 0.7, 0.1, 0.0], 3) == pytest.approx(0.8)


def test_top_k_mean_with_fewer_values_than_k():
    assert score.top_k_mean([0.6, 0.4], 3) == pytest.approx(0.5)


def test_top_k_mean_of_nothing():
    assert score.top_k_mean([], 3) == 0.0


def test_keyword_similarity_rewards_breadth_over_one_lucky_hit():
    """Top-1 would tie these; the mean of the best three should not."""
    chunk_vec = [1.0, 0.0, 0.0]
    one_perfect = [[1.0, 0.0, 0.0], [0.0, 1.0, 0.0], [0.0, 1.0, 0.0]]
    three_good = [[1.0, 0.2, 0.0], [1.0, 0.3, 0.0], [1.0, 0.4, 0.0]]

    assert score.keyword_similarity(chunk_vec, three_good) > \
        score.keyword_similarity(chunk_vec, one_perfect)


def test_keyword_similarity_with_no_keywords():
    assert score.keyword_similarity([1.0, 0.0], []) == 0.0


def test_aggregate_chunks_returns_best_and_top3_mean():
    best, top3 = score.aggregate_chunks([0.2, 0.9, 0.5, 0.7])
    assert best == pytest.approx(0.9)
    assert top3 == pytest.approx((0.9 + 0.7 + 0.5) / 3)


def test_aggregate_chunks_of_nothing():
    assert score.aggregate_chunks([]) == (0.0, 0.0)


def test_best_chunk_beats_averaging_for_a_diluted_description():
    """The requirements block is one chunk among many; averaging buries it."""
    chunk_scores = [0.2, 0.15, 0.85, 0.1]     # one strong chunk, three of blurb
    best, top3 = score.aggregate_chunks(chunk_scores)
    assert best == pytest.approx(0.85)
    assert top3 < best


# ── blending ─────────────────────────────────────────────────────────────

def test_keyword_mode_collapses_to_the_keyword_score():
    assert score.blend(0.9, 0.4, KEYWORD_WEIGHTS) == pytest.approx(0.4)


def test_resume_mode_weights_both_signals():
    weights = {'profile': 0.8, 'keyword': 0.2}
    assert score.blend(1.0, 0.0, weights) == pytest.approx(0.8)
    assert score.blend(0.5, 0.5, weights) == pytest.approx(0.5)


# ── 0-100 normalization ──────────────────────────────────────────────────

@pytest.mark.parametrize('value,expected', [
    (0.0, 0), (0.5, 50), (1.0, 100), (0.834, 83), (0.836, 84),
])
def test_to_score_maps_similarity_onto_100(value, expected):
    assert score.to_score(value) == expected


def test_to_score_clamps_out_of_range_values():
    """Cosine can go slightly negative; a negative score would read as a bug."""
    assert score.to_score(-0.3) == 0
    assert score.to_score(1.4) == 100


# ── ranking ──────────────────────────────────────────────────────────────

def test_higher_score_ranks_first():
    low = {'match_score': 40, 'company': 'A', 'title': 'A'}
    high = {'match_score': 90, 'company': 'Z', 'title': 'Z'}
    assert sorted([low, high], key=score.sort_key) == [high, low]


def test_llm_score_overrides_the_embedding_score():
    a = {'match_score': 90, 'llm_score': 20, 'company': 'A', 'title': 'A'}
    b = {'match_score': 30, 'llm_score': 95, 'company': 'B', 'title': 'B'}
    assert sorted([a, b], key=score.sort_key) == [b, a]


def test_unscored_postings_sort_last_but_are_kept():
    scored = {'match_score': 5, 'company': 'B', 'title': 'B'}
    unscored = {'match_score': None, 'company': 'A', 'title': 'A'}
    assert sorted([unscored, scored], key=score.sort_key) == [scored, unscored]


def test_zero_is_a_real_score_not_a_missing_one():
    zero = {'match_score': 0, 'company': 'B', 'title': 'B'}
    missing = {'match_score': None, 'company': 'A', 'title': 'A'}
    assert sorted([missing, zero], key=score.sort_key) == [zero, missing]


def test_ties_fall_back_to_keyword_relevance_then_name():
    a = {'match_score': 70, 'relevance_score': 1, 'company': 'Acme', 'title': 'T'}
    b = {'match_score': 70, 'relevance_score': 3, 'company': 'Zeta', 'title': 'T'}
    assert sorted([a, b], key=score.sort_key) == [b, a]


# ── chunking ─────────────────────────────────────────────────────────────

def test_short_description_is_one_chunk():
    assert chunk('Short but real description.') == ['Short but real description.']


def test_empty_description_yields_nothing():
    assert chunk('') == []
    assert chunk('   \n  ') == []


def test_long_description_splits():
    text = '\n'.join(f'Paragraph {i} ' + 'word ' * 40 for i in range(20))
    chunks = chunk(text)
    assert len(chunks) > 1
    assert all(len(c) <= 1500 + 200 for c in chunks)


def test_chunks_overlap_so_boundaries_are_not_lost():
    """A requirement straddling a boundary should survive whole in one chunk."""
    text = '\n'.join(f'Sentence number {i} with some padding text.' for i in range(120))
    chunks = chunk(text, size=600, overlap=150)

    assert len(chunks) > 2
    # The tail of each chunk reappears at the head of the next.
    for first, second in zip(chunks, chunks[1:]):
        assert first[-100:] in second


def test_no_chunk_exceeds_the_size_limit():
    """An oversized chunk risks silent truncation by the embedding model."""
    text = '\n'.join(f'Paragraph {i} ' + 'word ' * 60 for i in range(40))
    assert all(len(c) <= 1000 for c in chunk(text, size=1000, overlap=200))


def test_a_single_oversized_paragraph_is_split():
    chunks = chunk('x' * 5000, size=1000, overlap=100)
    assert len(chunks) > 1
    assert all(len(c) <= 1000 for c in chunks)


def test_short_fragments_are_dropped_alongside_real_content():
    text = 'Requirements\n' + ('Real substantial content. ' * 60)
    chunks = chunk(text, size=1500, overlap=0, min_chars=200)
    assert all(len(c) >= 200 for c in chunks)


def test_a_terse_description_survives_the_length_floor():
    """The floor suppresses fragments, not genuinely short postings."""
    assert chunk('Intern wanted.', min_chars=200) == ['Intern wanted.']


# ── role sections ────────────────────────────────────────────────────────

STRIPE_SHAPED = """
<h2>Who we are</h2><p>Stripe is a financial infrastructure platform.</p>
<h2>About the team</h2><p>The team builds payments infrastructure at scale.</p>
<h3>What you'll do</h3><ul><li>Write Go services</li></ul>
<h3>Minimum requirements</h3><ul><li>Some experience with distributed systems</li></ul>
<h3>Pay and benefits</h3><p>Equity, medical, dental.</p>
"""


def test_sections_split_on_headings():
    parsed = sections('<h2>First</h2><p>One</p><h2>Second</h2><p>Two</p>')
    assert parsed == [('First', 'One'), ('Second', 'Two')]


def test_text_before_the_first_heading_is_its_own_section():
    parsed = sections('<p>Intro copy</p><h2>Requirements</h2><p>Go</p>')
    assert parsed[0] == ('', 'Intro copy')


def test_role_text_keeps_only_the_job():
    result = role_text(STRIPE_SHAPED)
    assert 'Write Go services' in result
    assert 'distributed systems' in result
    # The parts every posting from this employer shares.
    assert 'financial infrastructure platform' not in result
    assert 'Equity, medical, dental' not in result


def test_role_headings_written_in_the_third_person_still_match():
    """"What our Software Engineer Interns do" is as common as "What you'll do"."""
    html = (
        '<p>We are a proprietary trading firm.</p>'
        "<h3>What our Software Engineer Interns do</h3><ul><li>Build systems</li></ul>"
        '<h3>Key qualities in great candidates</h3><ul><li>Curiosity</li></ul>'
    )
    result = role_text(html)
    assert 'Build systems' in result and 'Curiosity' in result
    assert 'proprietary trading firm' not in result


def test_falls_back_to_dropping_boilerplate_when_no_role_heading_matches():
    html = (
        '<h2>About us</h2><p>We are a company.</p>'
        '<h2>The widget team</h2><p>You will build widgets all day long here.</p>'
        '<h2>Benefits</h2><p>Free lunch.</p>'
    )
    result = role_text(html)
    assert 'build widgets' in result
    assert 'We are a company' not in result and 'Free lunch' not in result


def test_falls_back_to_the_whole_description_without_headings():
    html = '<p>We need an intern to work on distributed systems infrastructure.</p>'
    assert 'distributed systems' in role_text(html)


def test_intro_blurb_is_dropped_when_enough_titled_content_survives():
    html = (
        '<p>' + 'Company history and mission statement. ' * 10 + '</p>'
        '<h2>The widget team</h2><p>' + 'You will build widgets. ' * 20 + '</p>'
    )
    result = role_text(html)
    assert 'build widgets' in result
    assert 'mission statement' not in result


def test_intro_is_kept_when_it_is_all_there_is():
    """A posting whose body sits above its only heading must not lose it."""
    html = '<p>' + 'Real role content about systems. ' * 10 + '</p><h2>Benefits</h2><p>Lunch</p>'
    assert 'Real role content' in role_text(html)


# ── centering reference ──────────────────────────────────────────────────

def test_reference_is_not_established_from_too_few_vectors(tmp_path):
    """A mean from a handful of postings describes them, not the model."""
    path = tmp_path / 'ref.json'
    assert reference_mod.establish('m', [[1.0, 2.0]] * 5, path) is None
    assert not path.exists()


def test_reference_is_established_and_reloaded(tmp_path):
    path = tmp_path / 'ref.json'
    vectors = [[float(i), 2.0] for i in range(reference_mod.MIN_SAMPLES)]
    mean = reference_mod.establish('m', vectors, path)

    assert mean[1] == pytest.approx(2.0)
    assert reference_mod.load('m', path) == mean


def test_reference_does_not_move_once_set(tmp_path):
    """Its whole purpose is to hold still, so scores stay comparable."""
    path = tmp_path / 'ref.json'
    first = reference_mod.establish('m', [[1.0]] * 30, path)
    second = reference_mod.establish('m', [[99.0]] * 30, path)
    assert first == second == reference_mod.load('m', path)


def test_references_are_per_model(tmp_path):
    path = tmp_path / 'ref.json'
    reference_mod.establish('nomic', [[1.0]] * 30, path)
    assert reference_mod.load('bge', path) is None


def test_centering_subtracts_the_mean():
    assert reference_mod.center([[3.0, 4.0]], [1.0, 1.0]) == [[2.0, 3.0]]


def test_centering_without_a_reference_is_a_no_op():
    assert reference_mod.center([[3.0, 4.0]], None) == [[3.0, 4.0]]


def test_centering_ignores_a_reference_of_the_wrong_size():
    """A mismatch means the reference came from another model."""
    assert reference_mod.center([[3.0, 4.0]], [1.0]) == [[3.0, 4.0]]


def test_reference_sha_distinguishes_references():
    assert reference_mod.sha(None) == 'none'
    assert reference_mod.sha([1.0, 2.0]) != reference_mod.sha([1.0, 2.1])


def test_changed_reference_invalidates_the_cache(store, cfg):
    """Scores computed against different references are not comparable."""
    posting = {'id': 'abc'}
    fp = cache_mod.fingerprint(make_profile(), cfg, 'ref-one')
    cache_mod.put(store, posting, 'desc', fp, ENTRY)

    other = cache_mod.fingerprint(make_profile(), cfg, 'ref-two')
    assert cache_mod.get(store, posting, 'desc', other) is None


# ── task prefixes ────────────────────────────────────────────────────────

def test_nomic_gets_its_task_prefixes():
    assert ollama.task_prefixes('nomic-embed-text') == (
        'search_query: ', 'search_document: '
    )


def test_other_models_get_no_prefixes():
    """Prefixing a model that wasn't trained with them just adds noise."""
    assert ollama.task_prefixes('bge-small') == ('', '')
    assert ollama.task_prefixes('mxbai-embed-large') == ('', '')


# ── cache ────────────────────────────────────────────────────────────────

@pytest.fixture
def cfg():
    return enhanced.resolve_config(None)


@pytest.fixture
def store(tmp_path, monkeypatch):
    """Redirect every piece of on-disk state so tests never touch the repo."""
    monkeypatch.setattr(cache_mod, 'CACHE_PATH', tmp_path / 'enhanced-cache.json')
    monkeypatch.setattr(
        reference_mod, 'REFERENCE_PATH', tmp_path / 'embedding-reference.json'
    )
    return {}


ENTRY = {
    'keyword_score': 71, 'profile_score': None, 'match_score': 71,
    'match_score_meanof3': 64, 'llm_score': None, 'match_reason': None,
}


def test_cache_round_trip(store, cfg):
    posting = {'id': 'abc'}
    fp = cache_mod.fingerprint(make_profile(), cfg)
    cache_mod.put(store, posting, 'the description', fp, ENTRY)

    hit = cache_mod.get(store, posting, 'the description', fp)
    assert hit['match_score'] == 71


def test_changed_description_invalidates(store, cfg):
    posting = {'id': 'abc'}
    fp = cache_mod.fingerprint(make_profile(), cfg)
    cache_mod.put(store, posting, 'original', fp, ENTRY)

    assert cache_mod.get(store, posting, 'rewritten', fp) is None


def test_changed_keywords_invalidate(store, cfg):
    posting = {'id': 'abc'}
    fp = cache_mod.fingerprint(make_profile(['distributed']), cfg)
    cache_mod.put(store, posting, 'desc', fp, ENTRY)

    other = cache_mod.fingerprint(make_profile(['marketing']), cfg)
    assert cache_mod.get(store, posting, 'desc', other) is None


def test_changed_weights_invalidate(store, cfg):
    posting = {'id': 'abc'}
    fp = cache_mod.fingerprint(make_profile(), cfg)
    cache_mod.put(store, posting, 'desc', fp, ENTRY)

    reweighted = Profile(
        mode='resume', text='', keywords=('distributed', 'systems'),
        weights={'profile': 0.5, 'keyword': 0.5},
    )
    assert cache_mod.get(store, posting, 'desc', cache_mod.fingerprint(reweighted, cfg)) is None


def test_changed_model_invalidates(store, cfg):
    posting = {'id': 'abc'}
    fp = cache_mod.fingerprint(make_profile(), cfg)
    cache_mod.put(store, posting, 'desc', fp, ENTRY)

    other_cfg = enhanced.resolve_config({'embedding_model': 'bge-small'})
    other = cache_mod.fingerprint(make_profile(), other_cfg)
    assert cache_mod.get(store, posting, 'desc', other) is None


def test_unknown_posting_is_a_miss(store, cfg):
    fp = cache_mod.fingerprint(make_profile(), cfg)
    assert cache_mod.get(store, {'id': 'never-seen'}, 'desc', fp) is None


def test_corrupt_cache_reads_as_empty(tmp_path):
    """Losing the cache costs a re-score; failing the run costs the whole run."""
    path = tmp_path / 'enhanced-cache.json'
    path.write_text('{not json at all')
    assert cache_mod.load(path) == {}


def test_missing_cache_reads_as_empty(tmp_path):
    assert cache_mod.load(tmp_path / 'nope.json') == {}


def test_cache_persists_to_disk(tmp_path, cfg):
    path = tmp_path / 'enhanced-cache.json'
    store = {}
    cache_mod.put(store, {'id': 'abc'}, 'desc', cache_mod.fingerprint(make_profile(), cfg), ENTRY)
    cache_mod.save(store, path)

    assert cache_mod.load(path)['abc']['match_score'] == 71


def test_meanof3_is_recorded_for_later_comparison(store, cfg):
    """Kept so max vs mean-of-top-3 can be settled on real output."""
    posting = {'id': 'abc'}
    fp = cache_mod.fingerprint(make_profile(), cfg)
    cache_mod.put(store, posting, 'desc', fp, ENTRY)
    assert store['abc']['match_score_meanof3'] == 64


# ── score_postings orchestration ─────────────────────────────────────────

@pytest.fixture
def fake_embed(monkeypatch):
    """Deterministic embeddings: text sharing words gets similar vectors."""
    calls = {'inputs': [], 'calls': []}

    def embed(base_url, model, texts, *, prefix='', **kwargs):
        calls['inputs'].extend(texts)
        calls['calls'].append({'prefix': prefix, 'texts': list(texts)})
        vectors = []
        for text in texts:
            words = set(text.lower().split())
            vectors.append([
                1.0 if term in words else 0.0
                for term in ('distributed', 'systems', 'kernel', 'marketing')
            ] + [0.01])
        return vectors

    monkeypatch.setattr(ollama, 'embed', embed)
    return calls


def test_postings_without_a_description_are_kept_and_marked(store, cfg, fake_embed):
    postings = [{'id': 'a', 'title': 'Intern', 'relevance_score': 1}]
    result = score.score_postings(postings, make_profile(), cfg)

    assert result[0]['enhanced_status'] == 'no_description'
    assert result[0]['match_score'] is None
    assert result[0]['relevance_score'] == 1      # untouched


def test_a_matching_description_scores_above_a_mismatched_one(store, cfg, fake_embed):
    postings = [
        {'id': 'a', 'title': 'Intern',
         'description_html': '<p>' + 'distributed systems work. ' * 20 + '</p>'},
        {'id': 'b', 'title': 'Intern',
         'description_html': '<p>' + 'marketing copywriting work. ' * 20 + '</p>'},
    ]
    score.score_postings(postings, make_profile(), cfg)

    assert postings[0]['enhanced_status'] == 'scored'
    assert postings[0]['match_score'] > postings[1]['match_score']


def test_keyword_mode_leaves_profile_score_empty(store, cfg, fake_embed):
    postings = [{'id': 'a', 'title': 'Intern',
                 'description_html': '<p>distributed systems</p>'}]
    score.score_postings(postings, make_profile(), cfg)
    assert postings[0]['profile_score'] is None
    assert postings[0]['keyword_score'] is not None


def test_relevance_score_is_never_overwritten(store, cfg, fake_embed):
    postings = [{'id': 'a', 'title': 'Intern', 'relevance_score': 2,
                 'description_html': '<p>distributed systems</p>'}]
    score.score_postings(postings, make_profile(), cfg)
    assert postings[0]['relevance_score'] == 2


def test_second_run_reuses_the_cache(tmp_path, monkeypatch, cfg, fake_embed):
    monkeypatch.setattr(cache_mod, 'CACHE_PATH', tmp_path / 'cache.json')
    posting = {'id': 'a', 'title': 'Intern',
               'description_html': '<p>' + 'distributed systems. ' * 20 + '</p>'}

    score.score_postings([dict(posting)], make_profile(), cfg)
    first = len(fake_embed['inputs'])

    fake_embed['inputs'].clear()
    again = [dict(posting)]
    score.score_postings(again, make_profile(), cfg)

    assert first > 0
    assert fake_embed['inputs'] == []            # nothing re-embedded
    assert again[0]['enhanced_status'] == 'scored'


def test_a_model_failure_does_not_lose_the_run(store, cfg, monkeypatch):
    def boom(*args, **kwargs):
        raise ollama.OllamaError('server went away')
    monkeypatch.setattr(ollama, 'embed', boom)

    postings = [{'id': 'a', 'title': 'Intern', 'relevance_score': 2,
                 'description_html': '<p>distributed systems</p>'}]
    result = score.score_postings(postings, make_profile(), cfg)

    assert result[0]['enhanced_status'] == 'error'
    assert result[0]['match_score'] is None
    assert result[0]['relevance_score'] == 2     # still reportable


def test_keywords_are_embedded_individually(store, cfg, fake_embed):
    """One vector per keyword: a single vector over all of them is a centroid
    that means none of them."""
    postings = [{'id': 'a', 'title': 'Intern',
                 'description_html': '<p>distributed systems</p>'}]
    score.score_postings(postings, make_profile(['distributed', 'systems']), cfg)

    keyword_call = fake_embed['calls'][0]
    assert keyword_call['texts'] == ['distributed', 'systems']
    assert keyword_call['prefix'] == 'search_query: '


def test_descriptions_are_embedded_as_documents(store, cfg, fake_embed):
    """The query and document sides go into different regions of nomic's
    space on purpose."""
    postings = [{'id': 'a', 'title': 'Intern',
                 'description_html': '<p>distributed systems</p>'}]
    score.score_postings(postings, make_profile(), cfg)

    assert fake_embed['calls'][1]['prefix'] == 'search_document: '
