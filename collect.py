"""Public literature metadata collector for the topic-based GCE library.

Python 3.10+, standard library only. Adapted from GCE-scholar: collection is
by topic query (topics.json) instead of fixed author ORCID. Papers qualify by
topic match, never by author name. Dates keep their supplied precision.
"""
import argparse
import concurrent.futures
import datetime
import html
import json
import re
import time
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from pathlib import Path

import classify

ROOT = Path(__file__).resolve().parent
API = 'https://www.ebi.ac.uk/europepmc/webservices/rest/'

def fetch(url):
    for attempt in range(3):
        try:
            req = urllib.request.Request(url, headers={'User-Agent': 'GCELatestLibrary/1.0 (public academic metadata)'})
            with urllib.request.urlopen(req, timeout=30) as response:
                return response.read().decode('utf-8')
        except Exception:
            if attempt == 2:
                raise
            time.sleep(2 ** attempt)

def plain(value):
    value = html.unescape(value or '')
    value = re.sub(r'</?(?:sub|sup|i|b|em|strong)\b[^>]*>', '', value, flags=re.I)
    return re.sub('<[^>]+>', ' ', value).strip()

def canonical_doi(value):
    if not isinstance(value, str):
        return ''
    value = value.strip().lower()
    if (not re.fullmatch(r'10\.\d{4,9}/[-._;()/:a-z0-9]+', value)
            or len(value) > 1000 or any(part in ('.', '..') for part in value.split('/'))):
        return ''
    return value

def matches_topic(paper, topic):
    """Verify admission on the normalized record. Europe PMC TITLE_ABS can
    return records whose stored title/abstract lack the term (matched via
    other indexed content), so the query alone does not prove admission.
    Same rule as crossref.matches_topic: matchGroups need one hit per group,
    otherwise any matchTerms entry is enough."""
    text = ((paper.get('title') or '') + ' ' + (paper.get('abstract') or '')).lower()
    groups = topic.get('matchGroups')
    if groups:
        return all(any(term.lower() in text for term in group if term)
                   for group in groups if group)
    terms = topic.get('matchTerms') or []
    return any(term.lower() in text for term in terms if term)

def resolve_window(args, today=None):
    """Return (from_date, to_date) as ISO strings for a collect run.

    Explicit --from-date/--to-date override the rolling --days window; the
    window is then the exact calendar range, so one month can be collected
    without re-fetching the months after it. Without explicit dates the
    behaviour is unchanged: [today - days, today].
    """
    today = today or datetime.datetime.now(datetime.timezone.utc).date()
    from_date = args.from_date or (today - datetime.timedelta(days=args.days)).isoformat()
    to_date = args.to_date or today.isoformat()
    start = datetime.date.fromisoformat(from_date)
    end = datetime.date.fromisoformat(to_date)
    if start > end:
        raise ValueError('from-date must not be after to-date: ' + from_date + ' > ' + to_date)
    return from_date, to_date


def topic_query(topic, from_date, to_date):
    """Build the Europe PMC query for one topic inside the rolling window."""
    base = (topic.get('query') or '').strip()
    if not base:
        raise ValueError('A topic query is required: ' + str(topic.get('id')))
    return base + ' AND FIRST_PDATE:[' + from_date + ' TO ' + to_date + ']'

def publication_date(value):
    """Keep supplied precision; never turn a missing day into day 01."""
    value = str(value or '').strip()
    iso = re.fullmatch(r'(\d{4})(?:-(\d{2})(?:-(\d{2}))?)?', value)
    if iso:
        year, month, day = iso.groups()
        try:
            datetime.date(int(year), int(month or 1), int(day or 1))
        except ValueError:
            return ''
        return value
    # Original issue date preserves precision; normalized dates may be padded.
    parts = re.fullmatch(r'(\d{4})(?:\s+([A-Za-z]{3})(?:\s+(\d{1,2}))?)?', value)
    if not parts:
        return ''
    year, month, day = parts.groups()
    if not month:
        return publication_date(year)
    months = {name: i for i, name in enumerate(
        ('jan', 'feb', 'mar', 'apr', 'may', 'jun', 'jul', 'aug', 'sep', 'oct', 'nov', 'dec'), 1)}
    number = months.get(month.lower())
    if not number:
        return ''
    return publication_date(f'{year}-{number:02d}' + (f'-{int(day):02d}' if day else ''))

def publication_dates(p):
    online = publication_date(p.get('electronicPublicationDate'))
    issue = publication_date(p.get('journalInfo', {}).get('dateOfPublication'))
    # Indexing, creation, and revision dates are not publication dates.
    date = online or issue or publication_date(p.get('pubYear'))
    return dict(publicationDate=date,
                datePrecision={4: 'year', 7: 'month', 10: 'day'}.get(len(date), ''),
                dateSource='online' if online else ('print' if issue else ''),
                onlinePublicationDate=online, printPublicationDate=issue)

def normalize(p):
    record = dict(id=p['source'] + ':' + p['id'], title=plain(p.get('title')), year=p.get('pubYear', ''),
                  journal=p.get('journalInfo', {}).get('journal', {}).get('title', ''),
                  abstract=plain(p.get('abstractText')), authors=p.get('authorString', ''),
                  doi=p.get('doi', ''), pmcid=p.get('pmcid', ''), oa=p.get('isOpenAccess') == 'Y',
                  citations=p.get('citedByCount', 0), license=p.get('license', ''),
                  url='https://europepmc.org/article/' + p['source'] + '/' + p['id'],
                  authorDetails=p.get('authorList', {}).get('author', []), **publication_dates(p))
    # Europe PMC core results carry the publication-type list; keep it so the
    # classifier can map 文献类型 without guessing from keywords alone.
    pub_types = p.get('pubTypeList', {}).get('pubType', []) if isinstance(p.get('pubTypeList'), dict) else []
    record['pubTypes'] = [t for t in pub_types if isinstance(t, str) and t.strip()]
    # Classification is computed for every record here; the caller strips it
    # for topics other than gce-core, so only gce-core papers keep it.
    record['categories'] = classify.classify_record(record)
    return record

def search(query, cursor='*', size=36):
    data = json.loads(fetch(API + 'search?' + urllib.parse.urlencode(dict(
        query=query + ' sort_date:y', cursorMark=cursor, pageSize=size, resultType='core', format='json'))))
    papers = [normalize(p) for p in data.get('resultList', {}).get('result', [])]
    nxt = data.get('nextCursorMark')
    return dict(papers=papers, total=data.get('hitCount', 0), cursor=nxt if papers and nxt != cursor else None)

def figure(pmcid):
    if not re.fullmatch(r'PMC\d+', pmcid):
        raise ValueError('Invalid PMCID')
    root = ET.fromstring(fetch(API + pmcid + '/fullTextXML'))
    candidates = []
    for node in root.iter():
        if node.tag in ('fig', 'abstract'):
            graphics = list(node.iter('graphic'))
            if not graphics:
                continue
            caption = plain(' '.join(node.itertext()))
            graphical = node.get('abstract-type') == 'graphical' or 'graphical abstract' in caption.lower()
            href = graphics[0].get('{http://www.w3.org/1999/xlink}href', '')
            candidates.append((0 if graphical else 1, href, caption[:1200]))
    if not candidates:
        return None
    candidates.sort(key=lambda x: x[0])
    page = fetch('https://pmc.ncbi.nlm.nih.gov/articles/' + pmcid + '/')
    images = re.findall(r'<img\b[^>]*\bsrc=[\"\x27]([^\"\x27]+)', page, re.I)
    for priority, href, caption in candidates:
        stem = href.rsplit('/', 1)[-1].rsplit('.', 1)[0]
        for src in images:
            if stem and stem in src.rsplit('/', 1)[-1] and ('/pmc/' in src):
                url = urllib.parse.urljoin('https://pmc.ncbi.nlm.nih.gov', html.unescape(src))
                if urllib.parse.urlparse(url).hostname not in ('cdn.ncbi.nlm.nih.gov', 'pmc.ncbi.nlm.nih.gov'):
                    continue
                return dict(url=url, kind='摘要图' if priority == 0 else '正文插图', caption=caption,
                            source='https://pmc.ncbi.nlm.nih.gov/articles/' + pmcid + '/')
    return None

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--all', action='store_true', help='Retrieve all indexed matches in the window')
    parser.add_argument('--days', type=int, default=365, help='Rolling window in days (default 365)')
    parser.add_argument('--from-date', default='', help='Window start YYYY-MM-DD; overrides --days')
    parser.add_argument('--to-date', default='', help='Window end YYYY-MM-DD; defaults to today')
    parser.add_argument('--output', type=Path, default=None,
                        help='Catalog file to write (default data/catalog.json); a chunk file holds only its window')
    parser.add_argument('--topic', action='append', help='Topic id to collect; repeat to select several (default: all)')
    parser.add_argument('--figures', type=int, default=4, help='Maximum OA articles to inspect per topic')
    args = parser.parse_args()
    if args.days <= 0:
        parser.error('days must be a positive integer')
    from_date, to_date = resolve_window(args)
    window_days = (datetime.date.fromisoformat(to_date) - datetime.date.fromisoformat(from_date)).days
    topics = json.loads((ROOT / 'topics.json').read_text(encoding='utf-8'))
    selected = {t['id'] for t in topics} if not args.topic else set(args.topic)
    if not selected <= {t['id'] for t in topics}:
        parser.error('Unknown topic: ' + ', '.join(sorted(selected - {t['id'] for t in topics})))
    master_path = ROOT / 'data' / 'catalog.json'
    path = args.output or master_path
    # Figures are inherited from the master catalog even when this run writes
    # a separate chunk file; the chunk file itself holds only its window.
    old = json.loads(master_path.read_text(encoding='utf-8')) if master_path.exists() else {'topics': {}}
    result = dict(updated=datetime.datetime.now(datetime.timezone.utc).isoformat(),
                  windowDays=window_days, fromDate=from_date, toDate=to_date, topics={})
    def one(t):
        try:
            query = topic_query(t, from_date, to_date)
            entry = search(query)
            seen = {p['id'] for p in entry['papers']}
            while entry['cursor']:
                page = search(query, entry['cursor'])
                entry['papers'].extend(p for p in page['papers'] if p['id'] not in seen)
                seen.update(p['id'] for p in page['papers'])
                entry['cursor'] = page['cursor']
                time.sleep(.2)
            previous = old['topics'].get(t['id'], {})
            admitted = [p for p in entry['papers'] if matches_topic(p, t)]
            dropped = len(entry['papers']) - len(admitted)
            entry['papers'] = admitted
            preserved = {p['id']: p for p in previous.get('papers', [])}
            budget = args.figures
            for p in entry['papers']:
                p['topics'] = [t['id']]
                # Categories are scoped to gce-core only; other topics keep
                # the plain record (pubTypes stays: it is source metadata).
                if t['id'] != classify.TOPIC:
                    p.pop('categories', None)
                prior = preserved.get(p['id'], {})
                for key in ('figure', 'fallbackFigure'):
                    if prior.get(key):
                        p[key] = prior[key]
                if not p.get('figure') and p['pmcid'] and p['oa'] and budget > 0:
                    budget -= 1
                    try:
                        p['figure'] = figure(p['pmcid'])
                    except Exception:
                        p['figure'] = None
            entry['query'] = query
            entry['complete'] = not bool(entry['cursor'])
            entry['updated'] = result['updated']
            print(t['name'], len(entry['papers']), '/', entry['total'],
                  ('(dropped ' + str(dropped) + ' without a topic term in title/abstract)') if dropped else '', flush=True)
        except Exception as exc:
            previous = old['topics'].get(t['id'], {})
            entry = dict(previous) if previous.get('query') == topic_query(t, from_date, to_date) else {'papers': [], 'query': topic_query(t, from_date, to_date), 'cursor': '*'}
            entry['error'] = str(exc)
            print(t['name'], 'FAILED', str(exc), flush=True)
        return t['id'], entry
    with concurrent.futures.ThreadPoolExecutor(max_workers=3) as pool:
        result['topics'] = dict(pool.map(one, [t for t in topics if t['id'] in selected]))
    # Keep unselected topics from the previous catalog instead of dropping them.
    # Only when writing back to the master catalog; a chunk file holds only
    # the topics it collected, so the merge step can union it cleanly.
    if path == master_path:
        for tid, entry in old.get('topics', {}).items():
            if tid not in result['topics']:
                result['topics'][tid] = entry
    # Tag papers that matched more than one topic.
    by_key = {}
    for tid, entry in result['topics'].items():
        for p in entry.get('papers', []):
            key = canonical_doi(p.get('doi')) or p['id']
            by_key.setdefault(key, []).append(p)
    for papers in by_key.values():
        ids = sorted({p['topics'][0] for p in papers})
        for p in papers:
            p['topics'] = ids
    if result['topics'] and all(e.get('error') for e in result['topics'].values()):
        raise RuntimeError('All topic requests failed; the existing catalog was kept unchanged')
    path.parent.mkdir(exist_ok=True)
    temp = path.with_suffix('.tmp')
    temp.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding='utf-8')
    temp.replace(path)

if __name__ == '__main__':
    main()
