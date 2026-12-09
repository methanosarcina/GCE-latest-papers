"""Merge one monthly chunk catalog into the master catalog.

The chunk is a catalog produced by:
    python collect.py --from-date <start> --to-date <end> --output data/chunk-<id>.json

Merging is a union by paper id within each topic. For a paper present in
both, the master copy wins: it carries enrich/publisher/graphics decorations
(figure, fallbackFigure, labSources, publisherImageStatus) that a fresh
collect copy may lack, since collect only inherits figure/fallbackFigure.
Safe to re-run: merging the same chunk twice changes nothing.

Topic entry metadata is recomputed from the union:
- complete: master AND chunk (the merged coverage is complete only if both are)
- total: the Europe PMC hitCount. When the chunk range contains the master
  range the chunk total already covers it; when the ranges are disjoint the
  totals add; on a partial overlap the total is unknown (None) rather than
  a double-counted guess.
- query: the topic query over the full accumulated date range.
- imageCount / crossrefCount: counted from the merged papers.

Top-level fromDate/toDate/windowDays follow the accumulated coverage.
The merged catalog is validated before it is written (same rules build.py
enforces); on failure nothing is written and the master is untouched.
"""
import argparse
import copy
import datetime
import json
from pathlib import Path

import collect

ROOT = Path(__file__).resolve().parent


def paper_key(paper):
    return paper.get('id') or ''


def merge_key(paper):
    """Deduplication key: canonical DOI when present, else the record id.

    The same paper can arrive under two ids (Europe PMC 'MED:...' vs
    Crossref 'DOI:...'), so unioning by id alone keeps both copies and the
    catalog gains a duplicate DOI within the topic.
    """
    return collect.canonical_doi(paper.get('doi')) or paper_key(paper)


def is_crossref_record(paper):
    return paper.get('metadataSource') == 'crossref'


DECORATIONS = ('figure', 'fallbackFigure', 'labSources', 'publisherImageStatus',
               'categories', 'pubTypes')


def resolve_duplicate(master_paper, chunk_paper):
    """Resolve two records for the same paper (same DOI, different ids).

    Europe PMC is authoritative, so its record wins; when it wins, any
    decorations the Crossref copy carries (figure etc.) are preserved onto
    it, mirroring crossref.preserve_images. When the master already holds
    the Europe PMC record, it stays and only gains missing decorations.
    """
    if is_crossref_record(master_paper) and not is_crossref_record(chunk_paper):
        merged = copy.deepcopy(chunk_paper)
        for key in DECORATIONS:
            if key in master_paper and key not in merged:
                merged[key] = copy.deepcopy(master_paper[key])
        return merged
    if not is_crossref_record(master_paper) and is_crossref_record(chunk_paper):
        merged = copy.deepcopy(master_paper)
        for key in DECORATIONS:
            if key in chunk_paper and key not in merged:
                merged[key] = copy.deepcopy(chunk_paper[key])
        return merged
    # Same source: the master copy wins, but a classification the master
    # lacks (e.g. written before categories existed) is carried over from
    # the chunk instead of being dropped by the merge.
    merged = copy.deepcopy(master_paper)
    for key in ('categories', 'pubTypes'):
        if key not in merged and key in chunk_paper:
            merged[key] = copy.deepcopy(chunk_paper[key])
    return merged


def merge_total(master_total, chunk_total, master_from, master_to, chunk_from, chunk_to):
    """Combine Europe PMC hitCounts for the merged date range."""
    if not isinstance(master_total, int) or not isinstance(chunk_total, int):
        return None
    if not (master_from and master_to and chunk_from and chunk_to):
        return master_total + chunk_total
    if chunk_from >= master_from and chunk_to <= master_to:
        # Chunk range is already inside the master range: its hits are
        # already counted, so the total is unchanged (re-merging is a no-op).
        return master_total
    if chunk_from <= master_from and chunk_to >= master_to:
        return chunk_total
    if chunk_to < master_from or chunk_from > master_to:
        return master_total + chunk_total
    return None


def merge_catalogs(master, chunk, topics):
    """Return a new catalog that is the union of master and chunk."""
    now = datetime.datetime.now(datetime.timezone.utc).isoformat()
    result = copy.deepcopy(master)
    master_topics = result.setdefault('topics', {})
    chunk_topics = chunk.get('topics', {}) if isinstance(chunk, dict) else {}
    chunk_from = chunk.get('fromDate') or ''
    chunk_to = chunk.get('toDate') or ''
    master_from = master.get('fromDate') or ''
    master_to = master.get('toDate') or ''
    merged_from = min(x for x in (master_from, chunk_from) if x) if (master_from or chunk_from) else ''
    merged_to = max(x for x in (master_to, chunk_to) if x) if (master_to or chunk_to) else ''
    for topic in topics:
        tid = topic['id']
        master_entry = master_topics.get(tid) or {}
        chunk_entry = chunk_topics.get(tid) or {}
        by_key = {}
        for paper in master_entry.get('papers', []):
            by_key.setdefault(merge_key(paper), copy.deepcopy(paper))
        for paper in chunk_entry.get('papers', []):
            key = merge_key(paper)
            if key in by_key:
                by_key[key] = resolve_duplicate(by_key[key], paper)
            else:
                by_key[key] = copy.deepcopy(paper)
        papers = list(by_key.values())
        entry = copy.deepcopy(master_entry) if master_entry else {}
        entry['papers'] = papers
        if master_entry:
            entry['complete'] = bool(master_entry.get('complete')) and bool(chunk_entry.get('complete'))
        else:
            entry['complete'] = bool(chunk_entry.get('complete'))
        entry['total'] = merge_total(master_entry.get('total'), chunk_entry.get('total'),
                                     master_from, master_to, chunk_from, chunk_to)
        if merged_from and merged_to:
            entry['query'] = collect.topic_query(topic, merged_from, merged_to)
        entry['updated'] = now
        entry['imageCount'] = sum(bool(p.get('figure')) for p in papers)
        entry['crossrefCount'] = sum(p.get('metadataSource') == 'crossref' for p in papers)
        if 'crossrefUpdated' not in entry:
            entry['crossrefUpdated'] = master_entry.get('crossrefUpdated', '')
        master_topics[tid] = entry
    # Re-tag papers that matched more than one topic. A paper's tags are the
    # topic entries that contain it -- not topics[0] of its copies, because a
    # copy arriving from the master already carries its full tag list, so
    # topics[0] is the alphabetically first tag, not the entry it sits in.
    # (Using topics[0] collapsed cross-topic papers to a single tag and
    # broke validation: e.g. MED:43013018 lost its gce-core tag.)
    containing = {}
    for tid, entry in master_topics.items():
        for paper in entry.get('papers', []):
            key = collect.canonical_doi(paper.get('doi')) or paper_key(paper)
            containing.setdefault(key, set()).add(tid)
    for tid, entry in master_topics.items():
        for paper in entry.get('papers', []):
            key = collect.canonical_doi(paper.get('doi')) or paper_key(paper)
            paper['topics'] = sorted(containing[key])
    result['updated'] = now
    result['fromDate'] = merged_from
    result['toDate'] = merged_to
    if merged_from and merged_to:
        result['windowDays'] = (datetime.date.fromisoformat(merged_to)
                                - datetime.date.fromisoformat(merged_from)).days
    return result


def validate_catalog(catalog, topics):
    """Same membership and tagging rules build.py enforces."""
    configured = {t['id'] for t in topics}
    entries = catalog.get('topics')
    if not isinstance(entries, dict) or set(entries) != configured:
        raise ValueError('Catalog topics do not match the configured topics')
    for tid, entry in entries.items():
        if not isinstance(entry, dict) or not isinstance(entry.get('papers'), list):
            raise ValueError('Invalid topic entry: ' + tid)
        for paper in entry['papers']:
            paper_topics = paper.get('topics')
            if (not isinstance(paper_topics, list) or not paper_topics
                    or not all(isinstance(t, str) and t in configured for t in paper_topics)):
                raise ValueError('Paper is missing valid topic tags: ' + tid)
            if tid not in paper_topics:
                raise ValueError('Paper is not tagged with its own topic: ' + tid)


def save_json(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix('.tmp')
    temporary.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding='utf8')
    temporary.replace(path)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--chunk', type=Path, required=True, help='Chunk catalog produced by collect.py --output')
    parser.add_argument('--master', type=Path, default=ROOT / 'data/catalog.json',
                        help='Master catalog to merge into (default data/catalog.json)')
    args = parser.parse_args()
    topics = json.loads((ROOT / 'topics.json').read_text(encoding='utf8'))
    master = json.loads(args.master.read_text(encoding='utf8'))
    chunk = json.loads(args.chunk.read_text(encoding='utf8'))
    merged = merge_catalogs(master, chunk, topics)
    validate_catalog(merged, topics)
    before = sum(len(e.get('papers', [])) for e in master.get('topics', {}).values())
    after = sum(len(e.get('papers', [])) for e in merged.get('topics', {}).values())
    save_json(args.master, merged)
    print(json.dumps({'merged': after - before, 'totalAssignments': after,
                      'fromDate': merged.get('fromDate'), 'toDate': merged.get('toDate'),
                      'windowDays': merged.get('windowDays')}, ensure_ascii=True))


if __name__ == '__main__':
    main()
