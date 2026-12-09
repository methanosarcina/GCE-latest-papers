"""Supplement the topic catalog with recent journal articles from Crossref.

Europe PMC records remain authoritative when the same DOI is already present.
Previously verified Crossref-only papers survive the rolling query window and
temporary API failures. Admission requires a topic term in the title or
abstract; author names and affiliations never grant admission.
"""
import argparse
import copy
import datetime
import json
import re
import time
import urllib.parse
from pathlib import Path

import collect
import classify

ROOT = Path(__file__).resolve().parent
API = 'https://api.crossref.org/works'
FIELDS = ('DOI,title,abstract,container-title,published,published-online,'
          'published-print,author,is-referenced-by-count,type,URL')
ROWS = 1000
DECORATIONS = ('figure', 'fallbackFigure', 'labSources')


def canonical_doi(value):
    """Accept an entire DOI, never a substring of an arbitrary URL or script."""
    if not isinstance(value, str):
        return ''
    value = value.strip().lower()
    if (not re.fullmatch(r'10\.\d{4,9}/[-._;()/:a-z0-9]+', value)
            or len(value) > 1000 or any(part in ('.', '..') for part in value.split('/'))):
        return ''
    return value


def clean(value):
    return re.sub(r'\s+', ' ', collect.plain(value if isinstance(value, str) else ''))


def matches_topic(title, abstract, topic):
    """A paper qualifies only when its title or abstract matches the topic.

    matchGroups is a list of groups; every group must have at least one term
    present. Without matchGroups, any single matchTerms entry is enough.
    """
    text = ((title or '') + ' ' + (abstract or '')).lower()
    groups = topic.get('matchGroups')
    if groups:
        return all(any(term.lower() in text for term in group if term)
                   for group in groups if group)
    terms = topic.get('matchTerms') or []
    return any(term.lower() in text for term in terms if term)


def parts_date(value):
    parts = value.get('date-parts') if isinstance(value, dict) else None
    if not isinstance(parts, list) or not parts or not isinstance(parts[0], list):
        return ''
    parts = parts[0]
    if not 1 <= len(parts) <= 3 or any(type(number) is not int for number in parts):
        return ''
    raw = '-'.join(f'{number:04d}' if i == 0 else f'{number:02d}'
                   for i, number in enumerate(parts))
    return collect.publication_date(raw)


def dates(work):
    online = parts_date(work.get('published-online'))
    printed = parts_date(work.get('published-print'))
    published = parts_date(work.get('published'))
    selected = online or printed or published
    return dict(publicationDate=selected,
                datePrecision={4: 'year', 7: 'month', 10: 'day'}.get(len(selected), ''),
                dateSource='online' if online else ('print' if printed else ('published' if published else '')),
                onlinePublicationDate=online, printPublicationDate=printed)


def normalize(work, topic):
    if not isinstance(work, dict) or work.get('type') != 'journal-article':
        return None
    doi = canonical_doi(work.get('DOI'))
    if not doi:
        return None
    title = work.get('title') or []
    title_text = clean(title[0] if isinstance(title, list) and title else '')
    abstract_text = clean(work.get('abstract'))
    if not matches_topic(title_text, abstract_text, topic):
        return None
    authors = []
    for author in work.get('author') or []:
        if not isinstance(author, dict):
            continue
        first, last = clean(author.get('given')), clean(author.get('family'))
        detail = dict(firstName=first, lastName=last,
                      fullName=' '.join(part for part in (first, last) if part) or clean(author.get('name')))
        authors.append(detail)
    publication = dates(work)
    journal = work.get('container-title') or []
    try:
        citations = max(0, int(work.get('is-referenced-by-count', 0)))
    except (ValueError, TypeError):
        citations = 0
    record = dict(id='DOI:' + doi, doi=doi, title=title_text,
                  journal=clean(journal[0] if isinstance(journal, list) and journal else ''),
                  abstract=abstract_text,
                  authors=', '.join(author['fullName'] for author in authors if author['fullName']),
                  authorDetails=authors, year=publication['publicationDate'][:4],
                  oa=False, pmcid='', license='', citations=citations,
                  url='https://doi.org/' + urllib.parse.quote(doi, safe='/'),
                  metadataSource='crossref', metadataURL=API + '/' + urllib.parse.quote(doi, safe='/'),
                  source='Crossref', type='journal-article', topics=[topic['id']], **publication)
    # Crossref has no pubType list, so classification falls back to title and
    # abstract keywords. Categories are scoped to gce-core only.
    if topic['id'] == classify.TOPIC:
        record['categories'] = classify.classify_record(record)
    return record


def fetch_works_topic(topic, from_date, to_date=None):
    """Fetch Crossref journal articles for one topic in [from_date, to_date].

    Without to_date the window is open-ended (the daily-refresh behaviour);
    with to_date the filter adds until-pub-date, so one month can be swept
    without re-scanning the months after it.
    """
    raw_terms = topic.get('crossrefTerms') or topic.get('matchTerms') or []
    terms = raw_terms if isinstance(raw_terms, str) else ' '.join(raw_terms)
    if not terms:
        raise ValueError('A topic needs match terms for the Crossref supplement: ' + str(topic.get('id')))
    cursor, seen = '*', set()
    papers = {}
    filters = f'from-pub-date:{from_date}'
    if to_date:
        filters += f',until-pub-date:{to_date}'
    filters += ',type:journal-article'
    while True:
        query = urllib.parse.urlencode({'query.bibliographic': terms,
                                        'filter': filters,
                                        'cursor': cursor, 'rows': ROWS, 'select': FIELDS})
        payload = json.loads(collect.fetch(API + '?' + query))
        message = payload.get('message', {})
        items = message.get('items')
        if not isinstance(items, list):
            raise ValueError('Crossref response did not contain an article list')
        for work in items:
            paper = normalize(work, topic)
            if paper:
                papers[paper['doi']] = paper
        # Crossref documents a short page as the end of cursor pagination.
        next_cursor = message.get('next-cursor')
        if len(items) < ROWS or not next_cursor:
            break
        seen.add(cursor)
        if not isinstance(next_cursor, str) or next_cursor in seen:
            raise ValueError('Crossref repeated a pagination cursor; cached results retained')
        cursor = next_cursor
        time.sleep(1.1)
    return list(papers.values())


def safe_cached(papers, topic):
    result = {}
    for paper in papers if isinstance(papers, list) else []:
        if not isinstance(paper, dict) or paper.get('metadataSource') != 'crossref' or paper.get('type') != 'journal-article':
            continue
        doi = canonical_doi(paper.get('doi'))
        if not doi or not matches_topic(paper.get('title'), paper.get('abstract'), topic):
            continue
        paper = copy.deepcopy(paper)
        paper.update(id='DOI:' + doi, doi=doi, source='Crossref',
                     url='https://doi.org/' + urllib.parse.quote(doi, safe='/'),
                     metadataURL=API + '/' + urllib.parse.quote(doi, safe='/'))
        paper['topics'] = [topic['id']]
        result[doi] = paper
    return result


def preserve_images(paper, previous):
    for key in DECORATIONS:
        if previous.get(key):
            paper[key] = copy.deepcopy(previous[key])


def supplement(catalog, topics, cache, *, selected=None, days=365, apply_only=False,
               today=None, now=None, from_date=None, to_date=None):
    today = today or datetime.datetime.now(datetime.timezone.utc).date()
    now = now or datetime.datetime.now(datetime.timezone.utc).isoformat()
    from_date = from_date or (today - datetime.timedelta(days=days)).isoformat()
    ids = {topic['id'] for topic in topics}
    selected = ids if selected is None else set(selected)
    if not selected <= ids:
        raise ValueError('Unknown topic: ' + ', '.join(sorted(selected - ids)))
    old_cache = cache.get('topics', {})
    refreshed = {'version': 1, 'updated': now, 'topics': {}}
    report = dict(updated=now, windowDays=days, fromDate=from_date, toDate=to_date,
                  policy='Journal articles whose title or abstract matches a topic term only; existing Europe PMC records preserved.',
                  topics=[])
    requests = 0
    for topic in topics:
        tid = topic['id']
        old = old_cache.get(tid, {})
        cached = safe_cached(old.get('papers'), topic)
        entry = catalog['topics'].get(tid)
        if entry is None:
            # Do not fabricate Europe PMC completeness or totals.
            raise ValueError('Topic is missing from the base catalog: ' + tid)
        current = {canonical_doi(paper.get('doi')): paper for paper in entry.get('papers', [])
                   if canonical_doi(paper.get('doi'))}
        for doi, paper in cached.items():
            preserve_images(paper, current.get(doi, {}))
        record = {key: copy.deepcopy(value) for key, value in old.items() if key != 'papers'}
        status, error = 'cached-only', ''
        if tid in selected and not apply_only:
            if requests:
                time.sleep(1.1)
            requests += 1
            record.update(lastAttempt=now, fromDate=from_date)
            if to_date:
                record['toDate'] = to_date
            try:
                for paper in fetch_works_topic(topic, from_date, to_date):
                    previous = cached.get(paper['doi'], {})
                    preserve_images(paper, previous)
                    preserve_images(paper, current.get(paper['doi'], {}))
                    cached[paper['doi']] = paper
                record.update(lastSuccess=now, status='ok')
                record.pop('error', None)
                status = 'ok'
            except Exception as exc:
                error = str(exc)
                status = 'unavailable'
                record.update(status=status, error=error)
        # Revalidate after merging; cached identities cannot grant name matches.
        cached = safe_cached(list(cached.values()), topic)
        # Cached gce-core papers predate classification; classify any that
        # still lack categories (keyword fallback: no pubType in Crossref).
        if tid == classify.TOPIC:
            for paper in cached.values():
                if 'categories' not in paper:
                    paper['categories'] = classify.classify_record(paper)
        record['papers'] = list(cached.values())
        refreshed['topics'][tid] = record
        existing_dois = {canonical_doi(paper.get('doi')) for paper in entry.get('papers', [])}
        added = 0
        for doi, paper in cached.items():
            if doi not in existing_dois:
                if tid != classify.TOPIC:
                    paper.pop('categories', None)
                entry.setdefault('papers', []).append(copy.deepcopy(paper))
                existing_dois.add(doi)
                added += 1
        entry['crossrefCount'] = sum(paper.get('metadataSource') == 'crossref' for paper in entry['papers'])
        entry['crossrefUpdated'] = record.get('lastSuccess', '')
        entry['imageCount'] = sum(bool(paper.get('figure')) for paper in entry['papers'])
        item = dict(id=tid, status=status, cached=len(cached), added=added,
                    lastSuccess=record.get('lastSuccess', ''))
        if error:
            item['error'] = error
        report['topics'].append(item)
        print(topic.get('name', tid), 'Crossref', status, 'cached', len(cached), 'added', added, flush=True)
    report['summary'] = dict(successfulQueries=sum(item['status'] == 'ok' for item in report['topics']),
                             failedQueries=sum(item['status'] == 'unavailable' for item in report['topics']),
                             cachedPapers=sum(item['cached'] for item in report['topics']),
                             addedPapers=sum(item['added'] for item in report['topics']))
    catalog['crossrefUpdated'] = now
    return refreshed, report


def positive_days(value):
    try:
        days = int(value)
    except ValueError:
        raise argparse.ArgumentTypeError('days must be a positive integer')
    if days <= 0:
        raise argparse.ArgumentTypeError('days must be a positive integer')
    return days


def read_json(path, fallback):
    return json.loads(path.read_text(encoding='utf8')) if path.exists() else fallback


def save_json(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix('.tmp')
    temporary.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding='utf8')
    temporary.replace(path)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--topic', action='append', help='Topic id to query; repeat to select several (default: all)')
    parser.add_argument('--days', type=positive_days, default=365)
    parser.add_argument('--from-date', default='', help='Window start YYYY-MM-DD; overrides --days')
    parser.add_argument('--to-date', default='', help='Window end YYYY-MM-DD; with --from-date bounds the sweep')
    parser.add_argument('--apply-only', action='store_true', help='Restore previously verified cache without network requests')
    args = parser.parse_args()
    catalog_path = ROOT / 'data/catalog.json'
    cache_path = ROOT / 'data/crossref.json'
    report_path = ROOT / 'data/source-report.json'
    topics = read_json(ROOT / 'topics.json', [])
    catalog = read_json(catalog_path, {'topics': {}})
    cache, report = supplement(catalog, topics, read_json(cache_path, {}),
                               selected=args.topic, days=args.days, apply_only=args.apply_only,
                               from_date=args.from_date or None, to_date=args.to_date or None)
    source_report = read_json(report_path, {})
    source_report['crossref'] = report
    save_json(cache_path, cache)
    save_json(catalog_path, catalog)
    save_json(report_path, source_report)
    print(json.dumps(report['summary']), flush=True)


if __name__ == '__main__':
    main()
