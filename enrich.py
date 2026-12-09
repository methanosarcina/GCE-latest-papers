"""Enrich topic-qualified records with OA full-text figures from PMC.

Never adds a paper. Images stay on source hosts unless a publisher module
caches them locally. Only figures verified by an actual image GET are kept.
"""
import argparse
import concurrent.futures
import datetime
import json
import re
import urllib.parse
import urllib.request
from pathlib import Path
import collect

ROOT = Path(__file__).resolve().parent
DOI = re.compile(r'10\.\d{4,9}/[-._;()/:A-Z0-9]+', re.I)

def canonical(value):
    match = DOI.search(urllib.parse.unquote(value or ''))
    if not match:
        # Nature's modern research article URLs omit their 10.1038 DOI prefix.
        # Restrict this conversion to official HTTPS article landing pages.
        try:
            parsed = urllib.parse.urlsplit(value or '')
            if (parsed.scheme == 'https' and parsed.hostname in ('nature.com', 'www.nature.com')
                and parsed.port in (None, 443) and parsed.username is None and parsed.password is None):
                article = re.fullmatch(r'/articles/(s\d{5}-\d{3}-\d{4,5}-[a-z0-9])/?', parsed.path)
                if article:
                    return '10.1038/' + article.group(1)
        except ValueError:
            pass
        return ''
    result = match.group(0).rstrip('.,;:').lower()
    while result.endswith(')') and result.count(')') > result.count('('):
        result = result[:-1]
    return result

def check_image(url):
    try:
        # Some public image hosts reject HEAD while serving normal image GETs.
        req = urllib.request.Request(url, headers={'User-Agent':'GCELatestLibrary/1.1'})
        with urllib.request.urlopen(req, timeout=12) as r:
            content_type = r.headers.get('Content-Type','').lower()
            payload = r.read(512)
            return bool(content_type.startswith('image/') and payload
                        and not re.search(br'<(?:!doctype\s+html|html|head|body)\b', payload, re.I))
    except Exception:
        return False

def save_json(path, data):
    temp = path.with_suffix('.tmp')
    temp.write_text(json.dumps(data,ensure_ascii=False,indent=2),encoding='utf8')
    temp.replace(path)

def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--all-oa', action='store_true', help='Inspect every remaining OA paper')
    parser.add_argument('--retry', action='store_true', help='Retry previously unsuccessful image extraction')
    args=parser.parse_args()
    catalog=json.loads((ROOT/'data/catalog.json').read_text(encoding='utf8'))
    topics=json.loads((ROOT/'topics.json').read_text(encoding='utf8'))
    cache_path=ROOT/'data/enrichment.json'
    cache=json.loads(cache_path.read_text(encoding='utf8')) if cache_path.exists() else {'figures':{},'attempts':{}}
    now=datetime.datetime.now(datetime.timezone.utc).isoformat()
    report={'updated':now,'policy':'Only existing topic-qualified papers may be enriched; no paper is added here.'}
    unique={}
    for t in topics:
        for paper in catalog['topics'][t['id']]['papers']:
            unique.setdefault(paper['id'],paper)
    candidates=[p for p in unique.values() if p.get('oa') and p.get('pmcid') and not cache['figures'].get(canonical(p.get('doi'))) and not p.get('figure') and (args.retry or p['id'] not in cache['attempts'])]
    if not args.all_oa:candidates=candidates[:30]
    def inspect_pmc(paper):
        try:
            fig=collect.figure(paper['pmcid'])
            if fig and check_image(fig['url']):
                fig.update(provider='pmc',match='pmcid',checkedAt=now)
                return paper,fig,'found'
            return paper,None,'no_verified_image'
        except Exception as e:return paper,None,str(e)[:180]
    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
        for index,(paper,fig,status) in enumerate(pool.map(inspect_pmc,candidates),1):
            cache['attempts'][paper['id']]={'checkedAt':now,'status':status}
            if fig:cache['figures'][canonical(paper.get('doi')) or paper['id']]=fig
            if index%20==0:
                save_json(cache_path,cache)
                print('OA images checked',index,'/',len(candidates),flush=True)
    for entry in catalog['topics'].values():
        for paper in entry['papers']:
            fig=cache['figures'].get(canonical(paper.get('doi')) or paper['id'])
            if fig and not ((paper.get('figure') or {}).get('provider') == 'publisher' or ((paper.get('figure') or {}).get('kind') == '摘要图' and fig.get('kind') != '摘要图')):
                paper['figure']=fig
        entry['imageCount']=sum(bool(p.get('figure')) for p in entry['papers'])
    # Shared papers must show the same best available image under every topic.
    preferred={}
    rank={'摘要图':0,'正文插图':1}
    for entry in catalog['topics'].values():
        for paper in entry['papers']:
            fig=paper.get('figure')
            if fig and (paper['id'] not in preferred or rank.get(fig['kind'],3)<rank.get(preferred[paper['id']]['kind'],3)):
                preferred[paper['id']]=fig
    for entry in catalog['topics'].values():
        for paper in entry['papers']:
            if paper['id'] in preferred:paper['figure']=preferred[paper['id']]
        entry['imageCount']=sum(bool(p.get('figure')) for p in entry['papers'])
    catalog['enrichedAt']=now
    report['summary']={'uniquePapers':len(unique),'withImages':sum(bool(p.get('figure')) for p in unique.values())}
    previous_report=ROOT/'data/source-report.json'
    if previous_report.exists():
        previous=json.loads(previous_report.read_text(encoding='utf8'))
        for key in ('publisher','publisherAttempts','crossref'):
            if key in previous:report[key]=previous[key]
    save_json(cache_path,cache)
    save_json(ROOT/'data/source-report.json',report)
    save_json(ROOT/'data/catalog.json',catalog)
    print(json.dumps(report['summary']),flush=True)

if __name__=='__main__':main()
