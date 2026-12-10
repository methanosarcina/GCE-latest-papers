"""Build the static library with a small index and one catalog per topic."""
import argparse
import json
import re
import shutil
from pathlib import Path

ROOT = Path(__file__).resolve().parent
SLUG = re.compile(r'[a-z0-9]+(?:-[a-z0-9]+)*')
PUBLIC_FILES = ('index.html', 'app.js', 'style.css', 'topics.json', 'categories.json',
                'data/catalog.json', 'data/source-report.json')


def read_json(path):
    return json.loads(path.read_text(encoding='utf8'))


def json_bytes(value):
    return json.dumps(value, ensure_ascii=False, separators=(',', ':')).encode('utf8')


def paper_topics(paper, configured):
    topics = paper.get('topics')
    if not isinstance(topics, list) or not topics:
        return None
    if not all(isinstance(t, str) and t in configured for t in topics):
        return None
    return sorted(set(topics))


def build_site(source=ROOT, output=None):
    source = Path(source).resolve()
    output = (Path(output) if output is not None else source / '_site').resolve()
    if output == source or output in source.parents:
        raise ValueError('Build output cannot replace the source directory or its parents')
    if source in output.parents:
        first = output.relative_to(source).parts[0]
        if first in {'.git', '.github', 'data', 'assets', 'tests'} or first in PUBLIC_FILES:
            raise ValueError('Build output must be a separate directory from source files')
    if output.exists() and not output.is_dir():
        raise ValueError('Build output must be a directory')

    topics = read_json(source / 'topics.json')
    catalog = read_json(source / 'data/catalog.json')
    if not isinstance(topics, list) or not isinstance(catalog, dict):
        raise ValueError('Invalid topic configuration or catalog')
    categories = read_json(source / 'categories.json')
    if not isinstance(categories, dict) or not isinstance(categories.get('dimensions'), list):
        raise ValueError('Invalid category configuration')
    known_categories = {}
    for dimension in categories['dimensions']:
        if not isinstance(dimension, dict) or not isinstance(dimension.get('id'), str):
            raise ValueError('Invalid category dimension')
        known_categories[dimension['id']] = {c['id'] for c in dimension.get('categories', [])
                                             if isinstance(c, dict) and isinstance(c.get('id'), str)}
        known_categories[dimension['id']].add(categories.get('unknownId', 'unknown'))
    # Per-topic dimension sets: each topic uses its own ordered subset of the
    # dimensions above; a paper's categories must only use its own topic's set.
    topic_dims = categories.get('topics')
    if not isinstance(topic_dims, dict):
        raise ValueError('Invalid category configuration')
    for tid, dim_ids in topic_dims.items():
        if not isinstance(dim_ids, list) or not dim_ids \
                or not all(isinstance(d, str) and d in known_categories for d in dim_ids):
            raise ValueError('Invalid category dimensions for topic: ' + str(tid))
    entries = catalog.get('topics')
    if not isinstance(entries, dict):
        raise ValueError('Catalog must contain topic entries')
    configured = {}
    for topic in topics:
        tid = topic.get('id') if isinstance(topic, dict) else None
        if not isinstance(tid, str) or not SLUG.fullmatch(tid):
            raise ValueError('Invalid topic id; only lowercase slugs are allowed')
        if tid in configured:
            raise ValueError('Duplicate topic id: ' + tid)
        if not (topic.get('query') or '').strip():
            raise ValueError('Topic is missing its Europe PMC query: ' + tid)
        configured[tid] = topic
    if not configured or set(entries) != set(configured):
        raise ValueError('Configured topics and catalog entries must match exactly')
    if set(topic_dims) != set(configured):
        raise ValueError('Category topics must match the configured topics')

    # Validate everything before writing a publishable output directory.
    index = {key: value for key, value in catalog.items() if key != 'topics'}
    index['topics'] = {}
    shards = {}
    for tid in configured:
        entry = entries[tid]
        if not isinstance(entry, dict) or not isinstance(entry.get('papers'), list):
            raise ValueError('Invalid topic entry: ' + tid)
        for paper in entry['papers']:
            if paper_topics(paper, configured) is None:
                raise ValueError('Paper is missing valid topic tags: ' + tid)
            paper_categories = paper.get('categories')
            if paper_categories is not None:
                if not isinstance(paper_categories, dict):
                    raise ValueError('Paper categories must be an object: ' + tid)
                allowed = set(topic_dims[tid])
                for dim_id, values in paper_categories.items():
                    if dim_id not in allowed or not isinstance(values, list) \
                            or not all(isinstance(v, str) and v in known_categories[dim_id] for v in values):
                        raise ValueError('Paper has an unknown category value: ' + tid)
        shards[tid] = json_bytes(entry)
        index['topics'][tid] = {
            **{key: value for key, value in entry.items() if key != 'papers'},
            'paperCount': len(entry['papers']),
            'file': 'data/topics/' + tid + '.json',
        }
    # Merged "all topics" shard, deduplicated by DOI then by record id.
    merged = {}
    for tid in configured:
        for paper in entries[tid]['papers']:
            key = (paper.get('doi') or '').lower() or paper['id']
            merged.setdefault(key, paper)
    all_entry = dict(updated=catalog.get('updated', ''), query='all topics',
                     complete=all(entries[tid].get('complete') for tid in configured),
                     total=None,
                     papers=sorted(merged.values(), key=lambda p: (p.get('publicationDate') or p.get('year') or '', p['id']), reverse=True))
    shards['all'] = json_bytes(all_entry)
    index['topics']['all'] = {
        'id': 'all', 'name': '全部主题', 'paperCount': len(merged),
        'file': 'data/topics/all.json',
    }
    public = [source / relative for relative in PUBLIC_FILES]
    for path in public:
        if not path.is_file() or path.is_symlink() or source not in path.resolve().parents:
            raise ValueError('Missing or unsafe public source file: ' + str(path))
    assets = source / 'assets'
    if assets.exists():
        if not assets.is_dir() or assets.is_symlink():
            raise ValueError('Assets must be a regular source directory')
        if any(path.is_symlink() for path in assets.rglob('*')):
            raise ValueError('Asset symlinks cannot be published')

    (output / 'data/topics').mkdir(parents=True, exist_ok=True)
    for path in public:
        destination = output / path.relative_to(source)
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(path, destination)
    if assets.exists():
        shutil.copytree(assets, output / 'assets', dirs_exist_ok=True)
    for tid, payload in shards.items():
        (output / 'data/topics' / (tid + '.json')).write_bytes(payload)
    payload = json_bytes(index)
    (output / 'data/catalog-index.json').write_bytes(payload)
    return {'output': str(output), 'topics': len(shards), 'indexBytes': len(payload),
            'shardBytes': {tid: len(value) for tid, value in shards.items()}}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, default=ROOT / '_site')
    args = parser.parse_args()
    print(json.dumps(build_site(output=args.output), ensure_ascii=True))


if __name__ == '__main__':
    main()
