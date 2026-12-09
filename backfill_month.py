"""Run one monthly chunk of the 12-month backfill, then record progress.

The 12-month window is 2025-12-07 -> 2026-12-07. It is split into 12
natural-month chunks, run most-recent-first so that an interrupted backfill
still leaves the freshest months covered. The 30-day catalog (2026-11-07 ->
2026-12-07) already exists, so chunk 1 (2026-11-01 -> 2026-12-07) mostly
re-validates known data and only adds 2026-11-01 -> 2026-11-06.

One chunk runs the full refresh chain for its month only:
    collect --from-date/--to-date --output data/chunks/chunk-<id>.json
    merge_chunk.py --chunk data/chunks/chunk-<id>.json
    crossref --from-date/--to-date
    enrich --all-oa
    publisher.py
    graphics.py --repository-limit 150 --max-seconds 600
    build.py --output _site
    inspect_project.py --root .

Every step is idempotent, so a failed chunk can be retried the next day
without duplicating data. Progress lives in data/backfill-state.json; the
master catalog is backed up before each merge, and if build.py fails the
master is restored from that backup. Never run more than one chunk per
invocation: the user decided the backfill runs over multiple days.

Usage:
    python backfill_month.py            run the next pending chunk
    python backfill_month.py --chunk 2026-10
    python backfill_month.py --list     show chunk status
    python backfill_month.py --dry-run  show what the next run would do
"""
import argparse
import datetime
import json
import shutil
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent
STATE_PATH = ROOT / 'data' / 'backfill-state.json'
CHUNKS_DIR = ROOT / 'data' / 'chunks'
BACKUP_DIR = ROOT / '.backups'

# Most recent first. Chunk 1 overlaps the existing 30-day catalog
# (2026-11-07 -> 2026-12-07) and only adds 2026-11-01 -> 2026-11-06.
CHUNKS = [
    {'id': '2026-11', 'from': '2026-11-01', 'to': '2026-12-07'},
    {'id': '2026-10', 'from': '2026-10-01', 'to': '2026-10-31'},
    {'id': '2026-09', 'from': '2026-09-01', 'to': '2026-09-30'},
    {'id': '2026-08', 'from': '2026-08-01', 'to': '2026-08-31'},
    {'id': '2026-07', 'from': '2026-07-01', 'to': '2026-07-31'},
    {'id': '2026-06', 'from': '2026-06-01', 'to': '2026-06-30'},
    {'id': '2026-05', 'from': '2026-05-01', 'to': '2026-05-31'},
    {'id': '2026-04', 'from': '2026-04-01', 'to': '2026-04-30'},
    {'id': '2026-03', 'from': '2026-03-01', 'to': '2026-03-31'},
    {'id': '2026-02', 'from': '2026-02-01', 'to': '2026-02-28'},
    {'id': '2026-01', 'from': '2026-01-01', 'to': '2026-01-31'},
    {'id': '2025-12', 'from': '2025-12-07', 'to': '2025-12-31'},
]


def load_state():
    if STATE_PATH.exists():
        state = json.loads(STATE_PATH.read_text(encoding='utf8'))
        known = {c['id'] for c in state.get('chunks', [])}
        if known != {c['id'] for c in CHUNKS}:
            # Keep recorded progress, adopt the current plan for anything new.
            by_id = {c['id']: c for c in state.get('chunks', [])}
            state['chunks'] = [by_id.get(c['id'], {**c, 'status': 'pending'}) for c in CHUNKS]
        return state
    return {'window': {'from': '2025-12-07', 'to': '2026-12-07'},
            'order': 'most-recent-first',
            'chunks': [{**c, 'status': 'pending'} for c in CHUNKS]}


def save_state(state):
    STATE_PATH.parent.mkdir(parents=True, exist_ok=True)
    temporary = STATE_PATH.with_suffix('.tmp')
    temporary.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding='utf8')
    temporary.replace(STATE_PATH)


def next_chunk(state):
    for chunk in state['chunks']:
        if chunk.get('status') in ('pending', 'failed'):
            return chunk
    return None


def catalog_stats():
    catalog = json.loads((ROOT / 'data/catalog.json').read_text(encoding='utf8'))
    assignments = 0
    dois = set()
    per_topic = {}
    for tid, entry in catalog.get('topics', {}).items():
        papers = entry.get('papers', [])
        per_topic[tid] = len(papers)
        assignments += len(papers)
        for paper in papers:
            if paper.get('doi'):
                dois.add(paper['doi'].lower())
    return {'assignments': assignments, 'uniqueDois': len(dois), 'perTopic': per_topic,
            'fromDate': catalog.get('fromDate'), 'toDate': catalog.get('toDate'),
            'windowDays': catalog.get('windowDays')}


def run_step(name, argv, log):
    started = time.monotonic()
    log.write(f'\n### {name}\n$ {" ".join(argv)}\n')
    log.flush()
    proc = subprocess.run(argv, cwd=ROOT, text=True, capture_output=True)
    elapsed = time.monotonic() - started
    log.write(proc.stdout)
    if proc.stderr:
        log.write(proc.stderr)
    log.write(f'[{name} exit={proc.returncode} {elapsed:.1f}s]\n')
    log.flush()
    print(f'{name}: exit={proc.returncode} {elapsed:.1f}s', flush=True)
    return proc, elapsed


def fail(state, chunk, error, log):
    chunk['status'] = 'failed'
    chunk['error'] = str(error)[:500]
    chunk['failedAt'] = datetime.datetime.now(datetime.timezone.utc).isoformat()
    save_state(state)
    log.write(f'\nFAILED: {error}\n')
    print(f'Chunk {chunk["id"]} FAILED: {error}', flush=True)
    return 1


def run_chunk(chunk_id=None):
    state = load_state()
    chunk = None
    if chunk_id:
        chunk = next((c for c in state['chunks'] if c['id'] == chunk_id), None)
        if chunk is None:
            raise ValueError('Unknown chunk id: ' + chunk_id)
        if chunk.get('status') == 'done':
            print(f'Chunk {chunk_id} is already done; nothing to do.')
            return 0
    else:
        chunk = next_chunk(state)
        if chunk is None:
            print('All 12 chunks are done; nothing to do.')
            return 0
    chunk_id = chunk['id']
    from_date, to_date = chunk['from'], chunk['to']
    chunk_path = CHUNKS_DIR / f'chunk-{chunk_id}.json'
    log_path = ROOT / 'data' / f'backfill-{chunk_id}.log'
    started = time.monotonic()
    before = catalog_stats()
    print(f'Chunk {chunk_id}: {from_date} -> {to_date}', flush=True)
    print(f'Before: {before["assignments"]} assignments / {before["uniqueDois"]} unique DOIs', flush=True)
    with log_path.open('w', encoding='utf8') as log:
        log.write(f'Backfill chunk {chunk_id}: {from_date} -> {to_date}\n')
        log.write(f'Before: {json.dumps(before, ensure_ascii=False)}\n')
        # 1. Collect this month only, into a chunk file (master untouched).
        proc, _ = run_step('collect', [sys.executable, 'collect.py', '--from-date', from_date,
                                       '--to-date', to_date, '--figures', '4',
                                       '--output', str(chunk_path)], log)
        if proc.returncode != 0:
            return fail(state, chunk, 'collect.py failed', log)
        # Validate the chunk before it touches the master catalog.
        chunk_catalog = json.loads(chunk_path.read_text(encoding='utf8'))
        topics = json.loads((ROOT / 'topics.json').read_text(encoding='utf8'))
        for topic in topics:
            entry = chunk_catalog.get('topics', {}).get(topic['id'])
            if entry is None or entry.get('error') or not entry.get('complete'):
                return fail(state, chunk,
                            f"collect incomplete for topic {topic['id']}: {entry.get('error') if entry else 'missing entry'}", log)
        # 2. Merge the chunk into the master (atomic write; master backed up).
        backup = BACKUP_DIR / f'catalog-before-chunk-{chunk_id}.json'
        BACKUP_DIR.mkdir(exist_ok=True)
        shutil.copyfile(ROOT / 'data/catalog.json', backup)
        proc, _ = run_step('merge', [sys.executable, 'merge_chunk.py', '--chunk', str(chunk_path)], log)
        if proc.returncode != 0:
            return fail(state, chunk, 'merge_chunk.py failed; master untouched', log)
        # 3. Crossref supplement for this month only (cache is cumulative).
        proc, _ = run_step('crossref', [sys.executable, 'crossref.py',
                                        '--from-date', from_date, '--to-date', to_date], log)
        if proc.returncode != 0:
            return fail(state, chunk, 'crossref.py failed', log)
        try:
            summary = json.loads(proc.stdout.strip().splitlines()[-1])
        except (ValueError, IndexError):
            summary = {}
        if summary.get('failedQueries'):
            return fail(state, chunk,
                        f"crossref failed queries: {summary.get('failedQueries')}", log)
        # 4. Images for the new papers only (caches make these incremental).
        for name, argv in (
                ('enrich', [sys.executable, 'enrich.py', '--all-oa']),
                ('publisher', [sys.executable, 'publisher.py']),
                ('graphics', [sys.executable, 'graphics.py', '--repository-limit', '150',
                              '--max-seconds', '600'])):
            proc, _ = run_step(name, argv, log)
            if proc.returncode != 0:
                return fail(state, chunk, f'{name} failed', log)
        # 5. Build and validate the site; restore the master if it fails.
        proc, _ = run_step('build', [sys.executable, 'build.py', '--output', '_site'], log)
        if proc.returncode != 0:
            shutil.copyfile(backup, ROOT / 'data/catalog.json')
            return fail(state, chunk, 'build.py failed; master restored from backup', log)
        proc, _ = run_step('inspect', [sys.executable,
                                       '.agents/skills/gce-latest-maintainer/scripts/inspect_project.py',
                                       '--root', '.'], log)
        if proc.returncode != 0:
            shutil.copyfile(backup, ROOT / 'data/catalog.json')
            return fail(state, chunk, 'inspect_project.py reported issues; master restored from backup', log)
    elapsed = time.monotonic() - started
    after = catalog_stats()
    added_dois = after['uniqueDois'] - before['uniqueDois']
    added_assignments = after['assignments'] - before['assignments']
    chunk['status'] = 'done'
    chunk['completedAt'] = datetime.datetime.now(datetime.timezone.utc).isoformat()
    chunk['durationSeconds'] = round(elapsed, 1)
    chunk['addedUniqueDois'] = added_dois
    chunk['addedAssignments'] = added_assignments
    chunk.pop('error', None)
    save_state(state)
    print(f'Chunk {chunk_id} done in {elapsed:.1f}s: +{added_dois} unique DOIs, '
          f'+{added_assignments} assignments '
          f'({after["assignments"]} assignments / {after["uniqueDois"]} unique DOIs total, '
          f'coverage {after["fromDate"]} -> {after["toDate"]})', flush=True)
    return 0


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--chunk', default='', help='Chunk id to run (default: next pending)')
    parser.add_argument('--list', action='store_true', help='Show chunk status and exit')
    parser.add_argument('--dry-run', action='store_true', help='Show what the next run would do')
    args = parser.parse_args()
    state = load_state()
    if args.list:
        for chunk in state['chunks']:
            extra = ''
            if chunk.get('status') == 'done':
                extra = (f" +{chunk.get('addedUniqueDois')} DOIs, "
                         f"{chunk.get('durationSeconds')}s, {chunk.get('completedAt', '')[:10]}")
            elif chunk.get('status') == 'failed':
                extra = f" error: {chunk.get('error', '')[:120]}"
            print(f"{chunk['id']}: {chunk['from']} -> {chunk['to']} [{chunk.get('status')}] {extra}")
        return 0
    if args.dry_run:
        chunk = next_chunk(state)
        if chunk is None:
            print('All 12 chunks are done; nothing to do.')
        else:
            print(f"Next: chunk {chunk['id']} ({chunk['from']} -> {chunk['to']})")
            print('Steps: collect -> merge -> crossref -> enrich -> publisher -> graphics -> build -> inspect')
        return 0
    return run_chunk(args.chunk or None)


if __name__ == '__main__':
    raise SystemExit(main())
