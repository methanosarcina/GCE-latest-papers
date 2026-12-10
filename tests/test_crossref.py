import argparse
import copy
import datetime
import json
import tempfile
import unittest
import urllib.parse
from pathlib import Path
from unittest.mock import patch

import crossref


class CrossrefTests(unittest.TestCase):
    def work(self, doi='10.1021/jacs.6c15079', title=None, abstract=None):
        return {'DOI': doi, 'type': 'journal-article',
                'title': [title or 'Genetic code expansion enables enzyme evolution'],
                'container-title': ['Journal of the American\nChemical Society'],
                'abstract': abstract or '<jats:p>A study of genetic code expansion.</jats:p>',
                'published-online': {'date-parts': [[2026, 10, 28]]},
                'author': [{'given': 'Jie', 'family': 'Wang'}],
                'is-referenced-by-count': 2,
                'URL': 'javascript:malicious-link-is-not-used'}

    def topics(self):
        return [{'id': 'gce-core', 'name': '遗传密码子拓展',
                 'query': 'TITLE_ABS:"genetic code expansion"',
                 'matchTerms': ['genetic code expansion', 'non-canonical amino acid'],
                 'crossrefTerms': 'genetic code expansion noncanonical amino acid'},
                {'id': 'directed-evolution', 'name': '蛋白质定向进化',
                 'query': 'TITLE_ABS:"directed evolution"',
                 'matchGroups': [['directed evolution'], ['protein', 'enzyme']],
                 'crossrefTerms': 'directed evolution protein'}]

    def topic(self):
        return self.topics()[0]

    def catalog(self):
        return {'updated': 'base-update', 'topics': {'gce-core': {
            'papers': [], 'total': 17, 'complete': True, 'updated': 'epmc-update',
            'query': 'TITLE_ABS:"genetic code expansion"'},
            'directed-evolution': {
            'papers': [], 'total': 5, 'complete': True, 'updated': 'epmc-update',
            'query': 'TITLE_ABS:"directed evolution"'}}}

    def cache(self, papers):
        return {'topics': {'gce-core': {'lastSuccess': 'previous-success', 'papers': papers},
                           'directed-evolution': {'lastSuccess': 'previous-success', 'papers': []}}}

    def supplement(self, catalog, cache=None, **kwargs):
        with patch('crossref.time.sleep'), patch('builtins.print'):
            return crossref.supplement(catalog, self.topics(), cache or {},
                                       today=datetime.date(2026, 11, 2), now='now', **kwargs)

    def test_topic_term_in_title_or_abstract_required_for_admission(self):
        self.assertIsNotNone(crossref.normalize(self.work(), self.topic()))
        off_topic = self.work(title='A new catalyst for organic synthesis',
                              abstract='A study of reaction rates.')
        self.assertIsNone(crossref.normalize(off_topic, self.topic()))
        abstract_only = self.work(title='A new catalyst', abstract='Using genetic code expansion.')
        self.assertIsNotNone(crossref.normalize(abstract_only, self.topic()))

    def test_match_groups_require_every_group(self):
        topic = self.topics()[1]
        self.assertIsNotNone(crossref.normalize(
            self.work(title='Directed evolution of a protein kinase'), topic))
        self.assertIsNone(crossref.normalize(
            self.work(title='Directed evolution of a ribozyme'), topic))
        self.assertIsNone(crossref.normalize(
            self.work(title='Rational design of a protein kinase'), topic))

    def test_normalize_classifies_with_the_topic_dimensions(self):
        topic = self.topics()[1]
        paper = crossref.normalize(
            self.work(title='Directed evolution of a protein kinase',
                      abstract='Continuous evolution with machine learning.'),
            topic)
        self.assertIsNotNone(paper)
        self.assertIn('evolution-method', paper['categories'])
        self.assertIn('continuous', paper['categories']['evolution-method'])
        self.assertNotIn('synthetase', paper['categories'])

    def test_normalized_metadata_uses_safe_doi_and_cleans_inline_markup(self):
        paper = crossref.normalize(self.work(), self.topic())
        self.assertEqual(paper['id'], 'DOI:10.1021/jacs.6c15079')
        self.assertEqual(paper['url'], 'https://doi.org/10.1021/jacs.6c15079')
        self.assertEqual(paper['metadataSource'], 'crossref')
        self.assertEqual(paper['metadataURL'], 'https://api.crossref.org/works/10.1021/jacs.6c15079')
        self.assertEqual(paper['title'], 'Genetic code expansion enables enzyme evolution')
        self.assertEqual(paper['journal'], 'Journal of the American Chemical Society')
        self.assertEqual(paper['abstract'], 'A study of genetic code expansion.')
        self.assertEqual(paper['topics'], ['gce-core'])
        self.assertFalse(paper['oa'])
        self.assertEqual(paper['pmcid'], '')

    def test_malicious_doi_and_non_article_types_cannot_be_added(self):
        for doi in ('javascript:alert(1)', 'https://evil.test/10.1021/paper',
                    '10.1021/../escape', '10.1021/paper?redirect=evil',
                    '10.1021/<script>', '10.1021/paper\nmore'):
            with self.subTest(doi=doi):
                self.assertIsNone(crossref.normalize(self.work(doi), self.topic()))
        for kind in ('posted-content', 'book-chapter', 'dataset', None):
            work = self.work()
            work['type'] = kind
            self.assertIsNone(crossref.normalize(work, self.topic()))

    def test_publication_dates_keep_true_precision_and_ignore_deposit_dates(self):
        for parts, value, precision in (([2026], '2026', 'year'),
                                        ([2026, 10], '2026-10', 'month'),
                                        ([2026, 10, 28], '2026-10-28', 'day')):
            with self.subTest(parts=parts):
                result = crossref.dates({'published-online': {'date-parts': [parts]},
                                        'published-print': {'date-parts': [[2026, 11, 1]]}})
                self.assertEqual(result['publicationDate'], value)
                self.assertEqual(result['datePrecision'], precision)
                self.assertEqual(result['dateSource'], 'online')
        self.assertEqual(crossref.dates({'created': {'date-parts': [[2026, 10, 28]]},
                                        'deposited': {'date-parts': [[2026, 10, 29]]}})['publicationDate'], '')
        self.assertEqual(crossref.dates({'published-online': {'date-parts': [[2026, 2, 30]]},
                                        'published-print': {'date-parts': [[2026, 11]]}})['publicationDate'], '2026-11')
        self.assertEqual(crossref.dates({'published': {'date-parts': [[2026]]}})['dateSource'], 'published')

    def test_cursor_pagination_and_filter_use_topic_terms_and_window(self):
        first = self.work('10.1021/first')
        last = self.work('10.1021/last')
        responses = [json.dumps({'message': {'items': [first] * 1000, 'next-cursor': 'next+/='}}),
                     json.dumps({'message': {'items': [last], 'next-cursor': 'unused'}})]
        with patch('collect.fetch', side_effect=responses) as fetch, patch('crossref.time.sleep'):
            papers = crossref.fetch_works_topic(self.topic(), '2025-11-02')
        self.assertEqual({paper['doi'] for paper in papers}, {'10.1021/first', '10.1021/last'})
        self.assertEqual(fetch.call_count, 2)
        first_query = urllib.parse.parse_qs(urllib.parse.urlsplit(fetch.call_args_list[0].args[0]).query)
        second_query = urllib.parse.parse_qs(urllib.parse.urlsplit(fetch.call_args_list[1].args[0]).query)
        self.assertEqual(first_query['filter'], ['from-pub-date:2025-11-02,type:journal-article'])
        self.assertEqual(first_query['rows'], ['1000'])
        self.assertEqual(first_query['cursor'], ['*'])
        self.assertEqual(second_query['cursor'], ['next+/='])
        self.assertIn('abstract', first_query['select'][0].split(','))
        self.assertIn('genetic code expansion', first_query['query.bibliographic'][0])

    def test_repeated_full_page_cursor_is_a_failed_query(self):
        response = json.dumps({'message': {'items': [self.work()] * 1000, 'next-cursor': '*'}})
        with patch('collect.fetch', return_value=response):
            with self.assertRaisesRegex(ValueError, 'repeated'):
                crossref.fetch_works_topic(self.topic(), '2025-11-02')

    def test_existing_europe_pmc_doi_wins_without_metadata_replacement(self):
        catalog = self.catalog()
        existing = crossref.normalize(self.work(), self.topic())
        existing.update(id='MED:123', metadataSource='europepmc', title='Europe PMC title',
                        doi=existing['doi'].upper(), figure={'url': 'https://lab.edu/existing.png'})
        catalog['topics']['gce-core']['papers'] = [existing]
        before = copy.deepcopy(existing)
        with patch('crossref.fetch_works_topic', return_value=[crossref.normalize(self.work(), self.topic())]):
            cache, report = self.supplement(catalog)
        self.assertEqual(catalog['topics']['gce-core']['papers'], [before])
        self.assertEqual(report['summary']['addedPapers'], 0)
        self.assertEqual(catalog['topics']['gce-core']['crossrefCount'], 0)
        self.assertEqual(cache['topics']['gce-core']['papers'][0]['figure'], before['figure'])
        self.assertEqual(catalog['topics']['gce-core']['total'], 17)
        self.assertTrue(catalog['topics']['gce-core']['complete'])
        self.assertEqual(catalog['topics']['gce-core']['updated'], 'epmc-update')

    def test_success_merges_old_cache_outside_window_and_preserves_figures(self):
        previous = crossref.normalize(self.work('10.1021/older'), self.topic())
        previous.update(publicationDate='2020', figure={'url': 'https://lab.edu/older.png'})
        fresh = crossref.normalize(self.work(), self.topic())
        catalog = self.catalog()
        with patch('crossref.fetch_works_topic', return_value=[fresh]):
            cache, report = self.supplement(catalog, self.cache([previous]))
        self.assertEqual(len(catalog['topics']['gce-core']['papers']), 2)
        self.assertEqual(report['summary']['addedPapers'], 2)
        self.assertEqual(cache['topics']['gce-core']['lastSuccess'], 'now')
        restored = next(paper for paper in catalog['topics']['gce-core']['papers'] if paper['doi'] == '10.1021/older')
        self.assertEqual(restored['figure'], previous['figure'])
        # Simulate the next Europe PMC-only rebuild and restore from saved cache.
        rebuilt = self.catalog()
        with patch('crossref.fetch_works_topic', side_effect=RuntimeError('HTTP 503')):
            _, second_report = self.supplement(rebuilt, cache)
        self.assertEqual(len(rebuilt['topics']['gce-core']['papers']), 2)
        self.assertEqual(second_report['summary']['failedQueries'], 2)

    def test_failed_query_uses_only_prior_strictly_verified_cache(self):
        valid = crossref.normalize(self.work(), self.topic())
        wrong = copy.deepcopy(valid)
        wrong.update(doi='10.1021/wrong', title='Unrelated catalysis', abstract='No topic terms here.')
        malicious = copy.deepcopy(valid)
        malicious['doi'] = 'javascript:alert(1)'
        with patch('crossref.fetch_works_topic', side_effect=RuntimeError('HTTP 429')):
            catalog = self.catalog()
            cache, report = self.supplement(catalog, self.cache([valid, wrong, malicious]))
        self.assertEqual([paper['doi'] for paper in catalog['topics']['gce-core']['papers']], [valid['doi']])
        self.assertEqual(len(cache['topics']['gce-core']['papers']), 1)
        self.assertEqual(cache['topics']['gce-core']['lastSuccess'], 'previous-success')
        self.assertEqual(report['topics'][0]['error'], 'HTTP 429')

    def test_apply_only_uses_cache_without_network_and_copies_new_illustrations(self):
        paper = crossref.normalize(self.work(), self.topic())
        catalog = self.catalog()
        illustrated = copy.deepcopy(paper)
        illustrated.update(figure={'url': 'https://lab.edu/new.png'})
        catalog['topics']['gce-core']['papers'] = [illustrated]
        with patch('crossref.fetch_works_topic', side_effect=AssertionError('network forbidden')):
            cache, report = self.supplement(catalog, self.cache([paper]), apply_only=True)
        self.assertEqual(cache['topics']['gce-core']['papers'][0]['figure'], illustrated['figure'])
        self.assertEqual(report['summary']['successfulQueries'], 0)

    def test_cli_writes_cache_and_preserves_other_source_report_fields(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / 'data').mkdir()
            (root / 'topics.json').write_text(json.dumps(self.topics()), encoding='utf8')
            (root / 'data/catalog.json').write_text(json.dumps(self.catalog()), encoding='utf8')
            (root / 'data/crossref.json').write_text(json.dumps(self.cache([crossref.normalize(self.work(), self.topic())])), encoding='utf8')
            (root / 'data/source-report.json').write_text(json.dumps({'publisher': {'kept': True}}), encoding='utf8')
            with patch('crossref.ROOT', root), patch('sys.argv', ['crossref.py', '--apply-only']), patch('collect.fetch', side_effect=AssertionError('network')), patch('builtins.print'):
                crossref.main()
            report = json.loads((root / 'data/source-report.json').read_text(encoding='utf8'))
            self.assertEqual(report['publisher'], {'kept': True})
            self.assertEqual(report['crossref']['summary']['addedPapers'], 1)
            self.assertTrue((root / 'data/crossref.json').exists())

    def test_unknown_topic_or_nonpositive_window_is_rejected(self):
        with self.assertRaisesRegex(ValueError, 'Unknown topic'):
            self.supplement(self.catalog(), selected=['not-configured'])
        for value in ('0', '-1', 'abc', '1.5'):
            with self.subTest(value=value), self.assertRaises(argparse.ArgumentTypeError):
                crossref.positive_days(value)
        self.assertEqual(crossref.positive_days('365'), 365)


if __name__ == '__main__':
    unittest.main()
