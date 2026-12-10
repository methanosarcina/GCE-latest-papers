"""Backfill categories for the papers already in the catalog, all topics.

For Europe PMC records, pubTypeList is fetched from the Europe PMC search
API (one DOI query per paper without pubTypes) so 文献类型 uses the real
publication type instead of keyword guessing. Crossref records have no
pubType list and fall back to title/abstract keywords.

Each topic is classified with its own dimension set (categories.json
``topics`` map); a cross-topic paper carries the categories of the topic
entry it sits in. Safe to re-run: pubTypes are only fetched when missing,
and classification is recomputed from the current categories.json rules.

Usage:
    python classify_catalog.py [--dry-run]
"""
import argparse
import copy
import datetime
import json
import shutil
import urllib.parse
import urllib.request
from pathlib import Path

import classify
import collect

ROOT = Path(__file__).resolve().parent
CATALOG_PATH = ROOT / 'data' / 'catalog.json'
CROSSREF_PATH = ROOT / 'data' / 'crossref.json'
BACKUP_DIR = ROOT / '.backups'


def fetch_pub_types_epmc(pmids):
    """One batched Europe PMC EXT_ID query. Returns {pmid: [pubTypes]}.

    A single attempt: Europe PMC is the project's primary source, but it is
    slow/flaky from this host, so a failure falls back to PubMed E-utilities
    (same underlying records; MED ids are PubMed ids).
    """
    query = ' OR '.join('EXT_ID:' + pmid for pmid in pmids)
    url = collect.API + 'search?' + urllib.parse.urlencode(
        dict(query=query, format='json', resultType='core', pageSize=len(pmids)))
    try:
        req = urllib.request.Request(url, headers={'User-Agent': 'GCELatestLibrary/1.0 (public academic metadata)'})
        with urllib.request.urlopen(req, timeout=30) as response:
            data = json.loads(response.read().decode('utf-8'))
    except Exception:
        return None
    result = {}
    for record in data.get('resultList', {}).get('result', []):
        pmid = str(record.get('id', ''))
        pub_types = record.get('pubTypeList', {}).get('pubType', [])
        result[pmid] = [t for t in pub_types if isinstance(t, str) and t.strip()]
    return result


def fetch_pub_types_eutils(pmids):
    """One batched PubMed E-utilities efetch; parse MEDLINE PT lines.

    Returns {pmid: [publication types]}. The PT vocabulary matches the
    Europe PMC pubType list (Journal Article, Review, ...).
    """
    url = ('https://eutils.ncbi.nlm.nih.gov/entrez/eutils/efetch.fcgi?db=pubmed'
           '&id=' + ','.join(pmids) + '&rettype=medline&retmode=text')
    try:
        req = urllib.request.Request(url, headers={'User-Agent': 'GCELatestLibrary/1.0 (public academic metadata)'})
        with urllib.request.urlopen(req, timeout=30) as response:
            text = response.read().decode('utf-8')
    except Exception:
        return None
    result = {}
    current = None
    for line in text.splitlines():
        if line.startswith('PMID- '):
            current = line[6:].strip()
            result[current] = []
        elif line.startswith('PT  - ') and current is not None:
            result[current].append(line[6:].strip())
    return result


def fetch_pub_types(pmids):
    """Return {pmid: [pubTypes]} for MED records, trying Europe PMC first."""
    if not pmids:
        return {}
    result = fetch_pub_types_epmc(pmids)
    if result is not None:
        return result
    result = fetch_pub_types_eutils(pmids)
    if result is not None:
        return result
    return {}


def save_json(path, value):
    temporary = path.with_suffix('.tmp')
    temporary.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding='utf8')
    temporary.replace(path)


def coverage(papers, topic):
    """Count papers per dimension/category (and unknowns / empties).

    Only the topic's own dimensions are counted.
    """
    config = classify.load_config()
    counts = {}
    for dimension in classify.topic_dimensions(config, topic):
        dim_id = dimension['id']
        per_category = {c['id']: 0 for c in dimension['categories']}
        unknown = 0
        empty = 0
        for paper in papers:
            values = (paper.get('categories') or {}).get(dim_id, [])
            if not values:
                empty += 1
                continue
            for value in values:
                if value == config.get('unknownId', 'unknown'):
                    unknown += 1
                elif value in per_category:
                    per_category[value] += 1
        counts[dim_id] = {'categories': per_category, 'unknown': unknown, 'empty': empty}
    return counts


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--dry-run', action='store_true', help='Classify without writing files')
    args = parser.parse_args()

    catalog = json.loads(CATALOG_PATH.read_text(encoding='utf8'))
    crossref_cache = json.loads(CROSSREF_PATH.read_text(encoding='utf8')) if CROSSREF_PATH.exists() else {}

    fetched = 0
    failed_fetch = 0
    classified = 0
    per_topic = {}
    for tid, entry in catalog.get('topics', {}).items():
        papers = entry.get('papers', [])
        # Batch the pubType lookup: one Europe PMC query (fallback: one PubMed
        # E-utilities request) for all MED records instead of one call per paper.
        med_pmids = [p['id'][4:] for p in papers
                     if p.get('metadataSource') != 'crossref' and p['id'].startswith('MED:')
                     and not p.get('pubTypes')]
        pub_types_by_pmid = fetch_pub_types(med_pmids) if med_pmids else {}
        for paper in papers:
            is_crossref = paper.get('metadataSource') == 'crossref'
            if not is_crossref and not paper.get('pubTypes'):
                if paper['id'].startswith('MED:'):
                    pub_types = pub_types_by_pmid.get(paper['id'][4:], [])
                    if pub_types:
                        paper['pubTypes'] = pub_types
                        fetched += 1
                    else:
                        failed_fetch += 1
                # PPR (preprint) records have no PubMed entry; keyword fallback.
            paper['categories'] = classify.classify_record(paper, topic=tid)
            classified += 1
        per_topic[tid] = {'papers': len(papers), 'coverage': coverage(papers, tid)}

    # The Crossref cache holds the same papers; classify copies that still
    # lack categories so a later supplement run does not re-add them
    # unclassified.
    cache_classified = 0
    for tid, cache_entry in (crossref_cache.get('topics') or {}).items():
        for paper in cache_entry.get('papers', []):
            if 'categories' not in paper:
                paper['categories'] = classify.classify_record(paper, topic=tid)
                cache_classified += 1

    summary = {'classified': classified,
               'pubTypesFetched': fetched, 'pubTypesNotFound': failed_fetch,
               'crossrefCacheClassified': cache_classified,
               'topics': per_topic}
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    if args.dry_run:
        print('Dry run: nothing was written.')
        return 0

    stamp = datetime.datetime.now(datetime.timezone.utc).strftime('%Y%m%d-%H%M%S')
    BACKUP_DIR.mkdir(exist_ok=True)
    shutil.copyfile(CATALOG_PATH, BACKUP_DIR / f'catalog-before-classify-{stamp}.json')
    save_json(CATALOG_PATH, catalog)
    if CROSSREF_PATH.exists():
        save_json(CROSSREF_PATH, crossref_cache)
    print('Wrote data/catalog.json and data/crossref.json.')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
