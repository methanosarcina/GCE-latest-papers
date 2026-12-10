"""Keyword classifier for topic papers (per-topic dimensions, scheme B).

Pure functions: input is title + abstract + Europe PMC pubType list + topic
id, output is a mapping of dimension id -> list of category ids. Rules live
in categories.json so labels and keyword lists can change without touching
code. Each topic uses its own ordered dimension list (config['topics']);
dimensions shared by all topics (文献类型, 研究性质, 应用方向) are defined
once, and topic-specific dimensions (e.g. 合成酶体系 for gce-core,
进化方式 for directed-evolution, 负载类型 for ultrasound-prodrug) only
apply to their own topic.

Matching rules
--------------
* Single-token keywords (letters/digits/hyphens only) match with a
  "not preceded/followed by a lowercase letter" guard, so ``rat`` does not
  match ``separate`` and ``cho`` is never used bare. Multi-word phrases and
  dotted terms (``e. coli``) match as plain case-insensitive substrings.
* Dimension 1 (文献类型) prefers the Europe PMC pubType mapping; without
  pubType information it falls back to title/abstract keywords. Crossref
  records have no pubType and are journal articles by construction, so an
  unmatched one defaults to 研究论文. A record whose pubType list is present
  but maps to nothing (e.g. News) is marked 未明确.
* ``keyword`` dimensions always yield at least one category (未明确 when
  nothing matches). ``heuristic`` dimensions may yield an empty list.
* A paper may carry several categories in one dimension.
"""
import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent
CONFIG_PATH = ROOT / 'categories.json'
DEFAULT_TOPIC = 'gce-core'

_CONFIG = None


def load_config(path=None):
    """Load the category configuration (cached after the first read)."""
    global _CONFIG
    if path is not None:
        return json.loads(Path(path).read_text(encoding='utf8'))
    if _CONFIG is None:
        _CONFIG = json.loads(CONFIG_PATH.read_text(encoding='utf8'))
    return _CONFIG


_TOKEN = re.compile(r'^[a-z0-9][a-z0-9-]*$')
_PATTERN_CACHE = {}


def _pattern(keyword):
    """Compile one keyword into a case-insensitive matcher.

    Single tokens are guarded against partial-word matches; phrases match
    as substrings. The keyword is expected to be lowercase already.
    """
    pattern = _PATTERN_CACHE.get(keyword)
    if pattern is None:
        if _TOKEN.match(keyword):
            pattern = re.compile(r'(?<![a-z])' + re.escape(keyword) + r'(?![a-z])')
        else:
            pattern = re.compile(re.escape(keyword))
        _PATTERN_CACHE[keyword] = pattern
    return pattern


def _matches(text, keywords):
    return any(_pattern(keyword).search(text) for keyword in keywords or [])


def _dimension(config, dim_id):
    for dimension in config.get('dimensions', []):
        if dimension.get('id') == dim_id:
            return dimension
    raise ValueError('Unknown classification dimension: ' + dim_id)


def topic_dimensions(config, topic_id):
    """Ordered dimension dicts for one topic (config['topics'] map)."""
    topics = config.get('topics') or {}
    dim_ids = topics.get(topic_id)
    if dim_ids is None:
        raise ValueError('Unknown classification topic: ' + str(topic_id))
    return [_dimension(config, dim_id) for dim_id in dim_ids]


def _categories(dimension):
    return dimension.get('categories', [])


def _by_id(dimension, category_id):
    for category in _categories(dimension):
        if category.get('id') == category_id:
            return category
    return None


def _pubtype_map(dimension):
    mapping = {}
    for category in _categories(dimension):
        for pub_type in category.get('pubTypes', []):
            mapping[pub_type.strip().lower()] = category['id']
    return mapping


def classify_type(title, abstract, pub_types, dimension):
    """Dimension 1: 文献类型. pubType wins; keywords are the fallback."""
    mapped = set()
    mapping = _pubtype_map(dimension)
    for pub_type in pub_types or []:
        category_id = mapping.get(str(pub_type).strip().lower())
        if category_id:
            mapped.add(category_id)
    if mapped:
        for category_id in ('review', 'opinion', 'research'):
            if category_id in mapped:
                return [category_id]
        return sorted(mapped)
    review = _by_id(dimension, 'review')
    method = _by_id(dimension, 'method')
    opinion = _by_id(dimension, 'opinion')
    if review and (_matches(title, review.get('titleKeywords'))
                  or _matches(abstract, review.get('abstractPhrases'))):
        return ['review']
    if opinion and _matches(title, opinion.get('titleKeywords')):
        return ['opinion']
    if method and (_matches(title, method.get('titleKeywords'))
                  or _matches(abstract, method.get('abstractPhrases'))):
        return ['method']
    if pub_types:
        return ['unknown']
    return ['research']


def classify_keyword_dimension(title, abstract, dimension, unknown=True):
    """``keyword``-rule dimensions: title+abstract match, 未明确 fallback."""
    text = (title + ' ' + abstract).strip()
    found = [category['id'] for category in _categories(dimension)
             if _matches(text, category.get('keywords'))]
    if found:
        return found
    return ['unknown'] if unknown else []


def classify_heuristic_dimension(title, abstract, dimension):
    """``heuristic``-rule dimensions: title keywords, abstract phrases, plain keywords.

    May return an empty list; these rules are heuristic by design.
    """
    found = []
    for category in _categories(dimension):
        if (_matches(title, category.get('titleKeywords'))
                or _matches(abstract, category.get('abstractPhrases'))
                or _matches(title + ' ' + abstract, category.get('keywords'))):
            found.append(category['id'])
    return found


def classify_paper(title, abstract, pub_types=None, config=None, topic=DEFAULT_TOPIC):
    """Classify one paper under one topic. Returns {dimension_id: [category_id, ...]}.

    Each dimension dispatches on its ``rule`` field: ``type`` (pubType-first
    文献类型), ``keyword`` (always yields a category, 未明确 when nothing
    matches), ``heuristic`` (may yield an empty list).
    """
    config = config or load_config()
    title = (title or '').lower()
    abstract = (abstract or '').lower()
    result = {}
    for dimension in topic_dimensions(config, topic):
        rule = dimension.get('rule', 'heuristic')
        if rule == 'type':
            result[dimension['id']] = classify_type(title, abstract, pub_types, dimension)
        elif rule == 'keyword':
            result[dimension['id']] = classify_keyword_dimension(title, abstract, dimension)
        elif rule == 'heuristic':
            result[dimension['id']] = classify_heuristic_dimension(title, abstract, dimension)
        else:
            raise ValueError('Unknown classification rule: ' + str(rule))
    return result


def classify_record(paper, config=None, topic=None):
    """Classify a catalog paper record (title/abstract/pubTypes fields).

    The topic defaults to the record's first topic tag, falling back to
    gce-core for records without tags (e.g. unit-test fixtures).
    """
    if topic is None:
        topics = paper.get('topics') or []
        topic = topics[0] if topics else DEFAULT_TOPIC
    return classify_paper(paper.get('title'), paper.get('abstract'),
                          paper.get('pubTypes'), config=config, topic=topic)


def labels_for(categories, config=None):
    """Map {dimension_id: [category_id]} to {dimension_id: [label]}."""
    config = config or load_config()
    labels = {}
    unknown_label = config.get('unknownLabel', 'unknown')
    for dimension in config.get('dimensions', []):
        dim_id = dimension.get('id')
        by_id = {c['id']: c.get('label', c['id']) for c in _categories(dimension)}
        labels[dim_id] = [unknown_label if category_id == config.get('unknownId', 'unknown')
                          else by_id.get(category_id, category_id)
                          for category_id in (categories or {}).get(dim_id, [])]
    return labels
