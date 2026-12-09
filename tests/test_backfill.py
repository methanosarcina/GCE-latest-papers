import argparse
import copy
import datetime
import json
import unittest
import urllib.parse
from unittest.mock import patch

import collect
import crossref
import merge_chunk


def topic(tid='gce-core'):
    return {'id': tid, 'name': 'GCE',
            'query': 'TITLE_ABS:"genetic code expansion"',
            'matchTerms': ['genetic code expansion'],
            'crossrefTerms': 'code noncanonical'}


def paper(pid, doi=None, topics=None, figure=None):
    record = {'id': pid, 'doi': doi or '', 'title': 'T',
              'topics': topics if topics is not None else ['gce-core']}
    if figure:
        record['figure'] = figure
    return record


def catalog(from_date, to_date, entries):
    return {'updated': '2026-12-08T00:00:00+00:00', 'windowDays': 30,
            'fromDate': from_date, 'toDate': to_date, 'topics': entries}


class WindowTests(unittest.TestCase):
    def test_explicit_dates_override_days(self):
        args = argparse.Namespace(days=365, from_date='2026-10-01', to_date='2026-10-31')
        self.assertEqual(collect.resolve_window(args), ('2026-10-01', '2026-10-31'))

    def test_default_window_is_rolling_from_today(self):
        args = argparse.Namespace(days=30, from_date='', to_date='')
        today = datetime.date(2026, 12, 7)
        self.assertEqual(collect.resolve_window(args, today), ('2026-11-07', '2026-12-07'))

    def test_from_date_after_to_date_is_rejected(self):
        args = argparse.Namespace(days=365, from_date='2026-10-31', to_date='2026-10-01')
        with self.assertRaises(ValueError):
            collect.resolve_window(args)

    def test_invalid_date_is_rejected(self):
        args = argparse.Namespace(days=365, from_date='2026-02-30', to_date='2026-03-01')
        with self.assertRaises(ValueError):
            collect.resolve_window(args)


class CrossrefWindowTests(unittest.TestCase):
    def work(self, doi='10.1021/test'):
        return {'DOI': doi, 'type': 'journal-article',
                'title': ['Genetic code expansion study'],
                'abstract': 'Genetic code expansion in E. coli.',
                'container-title': ['J Test'], 'published-online': {'date-parts': [[2026, 10, 5]]},
                'author': [], 'is-referenced-by-count': 0}

    def test_to_date_adds_until_pub_date_filter(self):
        response = json.dumps({'message': {'items': [self.work()], 'next-cursor': None}})
        with patch('collect.fetch', return_value=response) as fetch, patch('crossref.time.sleep'):
            papers = crossref.fetch_works_topic(topic(), '2026-10-01', '2026-10-31')
        self.assertEqual([p['doi'] for p in papers], ['10.1021/test'])
        query = urllib.parse.parse_qs(urllib.parse.urlsplit(fetch.call_args.args[0]).query)
        self.assertEqual(query['filter'],
                         ['from-pub-date:2026-10-01,until-pub-date:2026-10-31,type:journal-article'])

    def test_no_to_date_keeps_open_ended_filter(self):
        response = json.dumps({'message': {'items': [self.work()], 'next-cursor': None}})
        with patch('collect.fetch', return_value=response) as fetch, patch('crossref.time.sleep'):
            crossref.fetch_works_topic(topic(), '2026-10-01')
        query = urllib.parse.parse_qs(urllib.parse.urlsplit(fetch.call_args.args[0]).query)
        self.assertEqual(query['filter'], ['from-pub-date:2026-10-01,type:journal-article'])


class MergeTotalTests(unittest.TestCase):
    def test_chunk_containing_master_range_uses_chunk_total(self):
        self.assertEqual(merge_chunk.merge_total(71, 80, '2026-11-07', '2026-12-07',
                                                 '2026-11-01', '2026-12-07'), 80)

    def test_disjoint_ranges_add_totals(self):
        self.assertEqual(merge_chunk.merge_total(71, 40, '2026-11-07', '2026-12-07',
                                                 '2026-10-01', '2026-10-31'), 111)

    def test_partial_overlap_is_unknown_not_double_counted(self):
        self.assertIsNone(merge_chunk.merge_total(71, 40, '2026-11-07', '2026-12-07',
                                                  '2026-11-01', '2026-11-20'))

    def test_missing_total_is_unknown(self):
        self.assertIsNone(merge_chunk.merge_total(None, 40, '2026-11-07', '2026-12-07',
                                                  '2026-10-01', '2026-10-31'))


class MergeCatalogTests(unittest.TestCase):
    def setUp(self):
        self.topics = [topic(), {'id': 'directed-evolution', 'name': 'DE',
                                 'query': 'TITLE_ABS:"directed evolution"',
                                 'matchTerms': ['directed evolution']}]

    def test_union_keeps_master_copy_for_duplicates(self):
        master = catalog('2026-11-07', '2026-12-07', {
            'gce-core': {'papers': [paper('MED:1', '10.1000/a', figure={'url': 'https://lab.edu/a.png'})],
                         'query': 'Q', 'complete': True, 'total': 10},
            'directed-evolution': {'papers': [], 'query': 'Q', 'complete': True, 'total': 5}})
        chunk = catalog('2026-11-01', '2026-12-07', {
            'gce-core': {'papers': [paper('MED:1', '10.1000/a'),
                                    paper('MED:2', '10.1000/b')],
                         'query': 'Q', 'complete': True, 'total': 12},
            'directed-evolution': {'papers': [], 'query': 'Q', 'complete': True, 'total': 6}})
        merged = merge_chunk.merge_catalogs(master, chunk, self.topics)
        papers = merged['topics']['gce-core']['papers']
        self.assertEqual({p['id'] for p in papers}, {'MED:1', 'MED:2'})
        kept = next(p for p in papers if p['id'] == 'MED:1')
        self.assertEqual(kept['figure'], {'url': 'https://lab.edu/a.png'})
        self.assertEqual(merged['fromDate'], '2026-11-01')
        self.assertEqual(merged['toDate'], '2026-12-07')
        self.assertEqual(merged['windowDays'], 36)
        self.assertEqual(merged['topics']['gce-core']['total'], 12)
        self.assertTrue(merged['topics']['gce-core']['complete'])

    def test_merge_preserves_categories_and_carries_them_over(self):
        master_categories = {'type': ['review'], 'host': ['unknown'],
                             'synthetase': ['unknown'], 'nature': [], 'innovation': [], 'application': []}
        chunk_categories = {'type': ['research'], 'host': ['ecoli'],
                            'synthetase': ['pylrs'], 'nature': [], 'innovation': [], 'application': []}
        master_paper = paper('MED:1', '10.1000/a')
        master_paper['categories'] = dict(master_categories)
        master = catalog('2026-11-07', '2026-12-07', {
            'gce-core': {'papers': [master_paper, paper('MED:3', '10.1000/c')],
                         'query': 'Q', 'complete': True, 'total': 10},
            'directed-evolution': {'papers': [], 'query': 'Q', 'complete': True, 'total': 5}})
        chunk_paper = paper('MED:2', '10.1000/b')
        chunk_paper['categories'] = dict(chunk_categories)
        chunk_dup = paper('MED:3', '10.1000/c')
        chunk_dup['categories'] = dict(chunk_categories)
        chunk = catalog('2026-11-01', '2026-12-07', {
            'gce-core': {'papers': [paper('MED:1', '10.1000/a'), chunk_paper, chunk_dup],
                         'query': 'Q', 'complete': True, 'total': 12},
            'directed-evolution': {'papers': [], 'query': 'Q', 'complete': True, 'total': 6}})
        merged = merge_chunk.merge_catalogs(master, chunk, self.topics)
        by_id = {p['id']: p for p in merged['topics']['gce-core']['papers']}
        # The master copy wins for a duplicate, so its categories stay.
        self.assertEqual(by_id['MED:1']['categories'], master_categories)
        # A new paper from the chunk keeps its categories.
        self.assertEqual(by_id['MED:2']['categories'], chunk_categories)
        # A master copy without categories inherits them from the chunk.
        self.assertEqual(by_id['MED:3']['categories'], chunk_categories)

    def test_incomplete_chunk_marks_merged_coverage_incomplete(self):
        master = catalog('2026-11-07', '2026-12-07', {
            'gce-core': {'papers': [], 'query': 'Q', 'complete': True, 'total': 10},
            'directed-evolution': {'papers': [], 'query': 'Q', 'complete': True, 'total': 5}})
        chunk = catalog('2026-10-01', '2026-10-31', {
            'gce-core': {'papers': [], 'query': 'Q', 'complete': False, 'total': 8},
            'directed-evolution': {'papers': [], 'query': 'Q', 'complete': True, 'total': 4}})
        merged = merge_chunk.merge_catalogs(master, chunk, self.topics)
        self.assertFalse(merged['topics']['gce-core']['complete'])
        self.assertTrue(merged['topics']['directed-evolution']['complete'])
        self.assertEqual(merged['topics']['gce-core']['total'], 18)

    def test_cross_topic_paper_is_tagged_with_both_topics(self):
        master = catalog('2026-11-07', '2026-12-07', {
            'gce-core': {'papers': [paper('MED:1', '10.1000/a', ['gce-core'])],
                         'query': 'Q', 'complete': True, 'total': 10},
            'directed-evolution': {'papers': [], 'query': 'Q', 'complete': True, 'total': 5}})
        chunk = catalog('2026-10-01', '2026-10-31', {
            'gce-core': {'papers': [], 'query': 'Q', 'complete': True, 'total': 3},
            'directed-evolution': {'papers': [paper('MED:1', '10.1000/a', ['directed-evolution'])],
                                   'query': 'Q', 'complete': True, 'total': 4}})
        merged = merge_chunk.merge_catalogs(master, chunk, self.topics)
        for tid in ('gce-core', 'directed-evolution'):
            found = [p for p in merged['topics'][tid]['papers'] if p['id'] == 'MED:1']
            self.assertEqual(len(found), 1)
            self.assertEqual(found[0]['topics'], ['directed-evolution', 'gce-core'])

    def test_merging_the_same_chunk_twice_changes_nothing(self):
        master = catalog('2026-11-07', '2026-12-07', {
            'gce-core': {'papers': [paper('MED:1', '10.1000/a')], 'query': 'Q',
                         'complete': True, 'total': 10},
            'directed-evolution': {'papers': [], 'query': 'Q', 'complete': True, 'total': 5}})
        chunk = catalog('2026-10-01', '2026-10-31', {
            'gce-core': {'papers': [paper('MED:2', '10.1000/b')], 'query': 'Q',
                         'complete': True, 'total': 4},
            'directed-evolution': {'papers': [], 'query': 'Q', 'complete': True, 'total': 2}})
        once = merge_chunk.merge_catalogs(master, chunk, self.topics)
        twice = merge_chunk.merge_catalogs(once, chunk, self.topics)
        self.assertEqual(twice['topics']['gce-core']['total'], 14)
        self.assertEqual(len(twice['topics']['gce-core']['papers']), 2)

    def test_same_doi_under_two_ids_merges_to_one_epmc_record(self):
        # Regression: the Nov chunk re-found via Europe PMC two papers the
        # master only had as Crossref records (MED:43089510 vs
        # DOI:10.1021/jacs.6c20679; MED:43082074 vs DOI:10.1021/acs.jafc.6c11525).
        # Unioning by id kept both copies and broke inspect with a duplicate
        # DOI within the topic. Europe PMC is authoritative; its record wins
        # and the Crossref copy's figure is preserved onto it.
        crossref_paper = paper('DOI:10.1021/jacs.6c20679', '10.1021/jacs.6c20679',
                               ['gce-core'], figure={'url': 'https://lab.edu/x.png'})
        crossref_paper['metadataSource'] = 'crossref'
        master = catalog('2026-11-07', '2026-12-07', {
            'gce-core': {'papers': [crossref_paper], 'query': 'Q', 'complete': True, 'total': 10},
            'directed-evolution': {'papers': [], 'query': 'Q', 'complete': True, 'total': 5}})
        chunk = catalog('2026-11-01', '2026-12-07', {
            'gce-core': {'papers': [paper('MED:43089510', '10.1021/jacs.6c20679', ['gce-core'])],
                         'query': 'Q', 'complete': True, 'total': 12},
            'directed-evolution': {'papers': [], 'query': 'Q', 'complete': True, 'total': 6}})
        merged = merge_chunk.merge_catalogs(master, chunk, self.topics)
        papers = merged['topics']['gce-core']['papers']
        self.assertEqual(len(papers), 1)
        self.assertEqual(papers[0]['id'], 'MED:43089510')
        self.assertEqual(papers[0]['figure'], {'url': 'https://lab.edu/x.png'})
        merge_chunk.validate_catalog(merged, self.topics)

    def test_cross_topic_paper_keeps_full_tag_list(self):
        # Regression: a master copy already carries its full tag list, so
        # retagging must use the containing entries, not topics[0] (which
        # is the alphabetically first tag and collapsed MED:43013018 to
        # ['directed-evolution'], dropping gce-core).
        master = catalog('2026-11-07', '2026-12-07', {
            'gce-core': {'papers': [paper('MED:1', '10.1000/a',
                                          ['directed-evolution', 'gce-core'])],
                         'query': 'Q', 'complete': True, 'total': 10},
            'directed-evolution': {'papers': [paper('MED:1', '10.1000/a',
                                                    ['directed-evolution', 'gce-core'])],
                                   'query': 'Q', 'complete': True, 'total': 5}})
        chunk = catalog('2026-11-01', '2026-12-07', {
            'gce-core': {'papers': [paper('MED:1', '10.1000/a', ['gce-core'])],
                         'query': 'Q', 'complete': True, 'total': 12},
            'directed-evolution': {'papers': [], 'query': 'Q', 'complete': True, 'total': 6}})
        merged = merge_chunk.merge_catalogs(master, chunk, self.topics)
        for tid in ('gce-core', 'directed-evolution'):
            found = [p for p in merged['topics'][tid]['papers'] if p['id'] == 'MED:1']
            self.assertEqual(len(found), 1)
            self.assertEqual(found[0]['topics'], ['directed-evolution', 'gce-core'])
        merge_chunk.validate_catalog(merged, self.topics)

    def test_validation_rejects_paper_missing_topic_tags(self):
        bad = catalog('2026-11-07', '2026-12-07', {
            'gce-core': {'papers': [paper('MED:1', '10.1000/a', [])], 'query': 'Q',
                         'complete': True, 'total': 10},
            'directed-evolution': {'papers': [], 'query': 'Q', 'complete': True, 'total': 5}})
        with self.assertRaises(ValueError):
            merge_chunk.validate_catalog(bad, self.topics)


if __name__ == '__main__':
    unittest.main()
