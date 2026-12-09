"""Read-only checks and compact counts for a topic-based latest GCE papers library."""
import argparse
import collections
import json
import re
from pathlib import Path


SLUG = re.compile(r'[a-z0-9]+(?:-[a-z0-9]+)*')
LOCAL_IMAGE = re.compile(r'assets/publisher/[a-f0-9]{32}\.(?:png|jpg|gif|webp)')
REQUIRED = ('topics.json', 'collect.py', 'build.py')


def find_root(explicit=None):
    if explicit is not None:
        candidate = Path(explicit).expanduser().resolve()
        if all((candidate / name).is_file() for name in REQUIRED):
            return candidate
        raise ValueError('The requested root is missing topics.json, collect.py, or build.py')
    starts = (Path.cwd().resolve(), Path(__file__).resolve().parent)
    seen = set()
    for start in starts:
        for candidate in (start, *start.parents):
            if candidate not in seen and all((candidate / name).is_file() for name in REQUIRED):
                return candidate
            seen.add(candidate)
    raise ValueError('Cannot find a latest papers library root; provide --root')


def read_json(path):
    return json.loads(path.read_text(encoding='utf8'))


def topic_terms(topic):
    terms = topic.get('crossrefTerms')
    if isinstance(terms, str):
        return [terms]
    if isinstance(terms, list):
        return [term for term in terms if isinstance(term, str)]
    return []


def matches_topic(paper, topic):
    """Mirror crossref.matches_topic: matchGroups require one hit per group;
    otherwise any matchTerms entry is enough. crossrefTerms are query terms
    only and must not be used as admission terms."""
    text = ' '.join(str(paper.get(field) or '') for field in ('title', 'abstract')).lower()
    groups = topic.get('matchGroups')
    if isinstance(groups, list) and groups:
        for group in groups:
            if not isinstance(group, list):
                return False
            if not any(isinstance(term, str) and term and term.lower() in text
                       for term in group):
                return False
        return True
    terms = topic.get('matchTerms')
    if not isinstance(terms, list):
        return False
    return any(isinstance(term, str) and term and term.lower() in text
               for term in terms)


def inspect(root, selected=None, recent=0):
    issues = []
    config = read_json(root / 'topics.json')
    catalog = read_json(root / 'data/catalog.json')
    report_path = root / 'data/source-report.json'
    report = read_json(report_path) if report_path.is_file() else {}
    if isinstance(config, dict):
        # Tolerate the object form {"topics": [...]}; the canonical form
        # (see build.py) is a top-level list of topic objects.
        config = config.get('topics')
    if not isinstance(config, list):
        raise ValueError('Topic configuration must be a topics list')
    if not isinstance(catalog, dict):
        raise ValueError('Catalog must be an object')
    entries = catalog.get('topics')
    if not isinstance(entries, dict):
        raise ValueError('Catalog must contain a topics object')
    if not isinstance(report, dict):
        raise ValueError('Source report must be an object when present')

    topics, integrity_ok = {}, True
    for index, topic in enumerate(config):
        if not isinstance(topic, dict):
            issues.append('Configuration row ' + str(index) + ' is not an object')
            integrity_ok = False
            continue
        tid = topic.get('id')
        if not isinstance(tid, str) or not SLUG.fullmatch(tid):
            issues.append('Configuration row ' + str(index) + ' has an unsafe topic id')
            continue
        if tid in topics:
            issues.append('Duplicate topic id: ' + tid)
            continue
        topics[tid] = topic
        if not isinstance(topic.get('query'), str) or not topic['query']:
            issues.append('Topic has no Europe PMC query: ' + tid)
            integrity_ok = False
        if not topic_terms(topic):
            issues.append('Topic has no Crossref terms: ' + tid)
            integrity_ok = False

    configured, present = set(topics), set(entries)
    config_only, catalog_only = sorted(configured - present), sorted(present - configured)
    if config_only or catalog_only:
        issues.append('Configuration and catalog membership differ')
    for tid in present:
        if not isinstance(tid, str) or not SLUG.fullmatch(tid):
            issues.append('Catalog contains an unsafe topic id')
    selected = set(selected) if selected else configured
    for tid in sorted(selected - configured):
        issues.append('Unknown selected topic: ' + tid)

    unique_dois, epmc_dois = set(), set()
    crossref_owners, all_owners = collections.defaultdict(set), collections.defaultdict(set)
    crossref_records = 0
    summaries = []
    for tid, topic in topics.items():
        if tid not in entries:
            continue
        entry = entries[tid]
        if not isinstance(entry, dict) or not isinstance(entry.get('papers'), list):
            issues.append('Invalid catalog entry: ' + tid)
            integrity_ok = False
            continue
        entry_query = entry.get('query') or ''
        topic_query = topic.get('query') or ''
        # collect.py stores the topic query with its FIRST_PDATE window
        # appended, so accept that form as well as the bare query.
        if entry_query != topic_query and not (
                entry_query.startswith(topic_query + ' AND FIRST_PDATE:[')
                and entry_query.endswith(']')):
            issues.append('Entry query differs from its topic configuration: ' + tid)
            integrity_ok = False
        seen, image_count, crossref_count = set(), 0, 0
        papers = []
        for index, paper in enumerate(entry['papers']):
            if not isinstance(paper, dict):
                issues.append('Invalid paper object: ' + tid + ' row ' + str(index))
                integrity_ok = False
                continue
            papers.append(paper)
            raw_doi = paper.get('doi')
            doi = raw_doi.strip().lower() if isinstance(raw_doi, str) else ''
            label = tid + ': ' + (doi or str(paper.get('id') or 'row ' + str(index)))
            if tid not in (paper.get('topics') or []):
                issues.append('Paper is missing its topic tag: ' + label)
                integrity_ok = False
            if not matches_topic(paper, topic) and paper.get('metadataSource') != 'crossref':
                issues.append('Europe PMC paper has no topic term in title or abstract: ' + label)
                integrity_ok = False
            if doi:
                if doi in seen:
                    issues.append('Duplicate DOI within a topic: ' + label)
                seen.add(doi)
                unique_dois.add(doi)
                all_owners[doi].add(tid)
            is_crossref = paper.get('metadataSource') == 'crossref'
            if is_crossref:
                crossref_count += 1
                crossref_records += 1
                if doi:
                    crossref_owners[doi].add(tid)
            elif doi:
                epmc_dois.add(doi)
            image_count += bool(paper.get('figure'))
            for field in ('figure', 'fallbackFigure'):
                figure = paper.get(field)
                if figure is None:
                    continue
                if not isinstance(figure, dict):
                    issues.append('Invalid ' + field + ' object: ' + label)
                    continue
                url = figure.get('url')
                if isinstance(url, str) and url.startswith(('https://', 'http://')):
                    continue
                if not isinstance(url, str) or not LOCAL_IMAGE.fullmatch(url):
                    issues.append('Unsafe local ' + field + ' path: ' + label)
                elif not (root / url).is_file():
                    issues.append('Missing local ' + field + ' asset: ' + label)
        if tid in selected:
            summary = {'id': tid, 'name': topic.get('name', tid),
                       'papers': len(entry['papers']), 'images': image_count,
                       'crossrefRecords': crossref_count}
            if recent:
                ordered = sorted(papers, key=lambda paper: (
                    str(paper.get('publicationDate') or paper.get('year') or ''),
                    str(paper.get('doi') or '')), reverse=True)
                summary['recent'] = [
                    {'title': paper.get('title', ''), 'doi': paper.get('doi', ''),
                     'publicationDate': paper.get('publicationDate') or paper.get('year', ''),
                     'metadataSource': paper.get('metadataSource') or 'europepmc'}
                    for paper in ordered[:recent]]
            summaries.append(summary)
    crossref_dois = set(crossref_owners)
    crossref_report = report.get('crossref') or {}
    return {'root': str(root), 'catalogUpdated': catalog.get('updated'),
            'topicIntegrity': integrity_ok,
            'membership': {'matches': not config_only and not catalog_only,
                           'configOnly': config_only, 'catalogOnly': catalog_only},
            'topics': summaries,
            'global': {'configuredTopics': len(topics), 'catalogTopics': len(entries),
                       'uniqueDOIs': len(unique_dois),
                       'crossTopicDuplicateDOIs': sum(len(owners) > 1 for owners in all_owners.values()),
                       'crossref': {'records': crossref_records, 'uniqueDOIs': len(crossref_dois),
                                    'europePMCOverlapDOIs': sorted(crossref_dois & epmc_dois),
                                    'crossTopicDuplicates': [
                                        {'doi': doi, 'topics': sorted(owners)}
                                        for doi, owners in sorted(crossref_owners.items()) if len(owners) > 1]}},
            'sourceReportUpdated': report.get('updated'),
            'crossrefReportUpdated': crossref_report.get('updated') if isinstance(crossref_report, dict) else None,
            'ok': not issues, 'issueCount': len(issues), 'issues': issues[:20]}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root', type=Path)
    parser.add_argument('--topic', action='append', help='Only print selected topic summaries; checks remain global')
    parser.add_argument('--recent', type=int, default=0)
    args = parser.parse_args()
    try:
        if args.recent < 0:
            raise ValueError('--recent must be nonnegative')
        result = inspect(find_root(args.root), args.topic, args.recent)
    except (ValueError, OSError, TypeError) as exc:
        result = {'ok': False, 'topicIntegrity': False, 'issues': [str(exc)], 'issueCount': 1}
    # ASCII JSON also preserves scientific characters on Windows terminals with
    # legacy output encodings; JSON readers recover the original Unicode text.
    print(json.dumps(result, ensure_ascii=True, separators=(',', ':')))
    return 0 if result['ok'] else 1


if __name__ == '__main__':
    raise SystemExit(main())
