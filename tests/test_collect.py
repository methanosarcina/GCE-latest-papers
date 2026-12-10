import json
import unittest
import tempfile
from pathlib import Path
from unittest.mock import patch
import collect

class CollectorTests(unittest.TestCase):
    def test_topic_query_requires_a_query_and_adds_the_rolling_window(self):
        with self.assertRaises(ValueError):
            collect.topic_query({'id': 'empty'}, '2025-12-07', '2026-12-07')
        query = collect.topic_query({'id': 'gce-core', 'query': 'TITLE_ABS:"genetic code expansion"'},
                                  '2025-12-07', '2026-12-07')
        self.assertEqual(query, 'TITLE_ABS:"genetic code expansion" AND FIRST_PDATE:[2025-12-07 TO 2026-12-07]')

    def test_europe_pmc_match_without_a_term_in_title_or_abstract_is_dropped(self):
        topic = {'id': 'gce-core', 'matchTerms': ['genetic code expansion', 'amber suppression']}
        paper = {'title': 'Glycan-mediated conjugation for antibody-drug conjugates',
                 'abstract': 'Site-specific conjugation without antibody engineering.'}
        self.assertFalse(collect.matches_topic(paper, topic))
        paper['abstract'] = 'Site-specific conjugation using amber suppression.'
        self.assertTrue(collect.matches_topic(paper, topic))
        grouped = {'id': 'enzyme-engineering',
                   'matchGroups': [['enzyme engineering'], ['protein', 'amino acid']]}
        self.assertFalse(collect.matches_topic(
            {'title': 'Evolution-inspired optimization for protein engineering',
             'abstract': 'Protein engineering needs efficient search.'}, grouped))
        self.assertTrue(collect.matches_topic(
            {'title': 'Enzyme engineering for plastic degradation',
             'abstract': 'The protein variant degrades plastic.'}, grouped))

    def test_catalog_contains_only_configured_topics_with_valid_tags(self):
        topics = json.loads((collect.ROOT / 'topics.json').read_text(encoding='utf8'))
        catalog = json.loads((collect.ROOT / 'data/catalog.json').read_text(encoding='utf8'))
        self.assertTrue(topics)
        self.assertEqual(len({t['id'] for t in topics}), len(topics))
        self.assertEqual(set(catalog['topics']), {t['id'] for t in topics})
        for topic in topics:
            entry = catalog['topics'][topic['id']]
            self.assertTrue(entry['query'].startswith(topic['query']))
            self.assertIn('FIRST_PDATE:[', entry['query'])
            for paper in entry['papers']:
                self.assertIn(topic['id'], paper['topics'])
                self.assertTrue(set(paper['topics']) <= {t['id'] for t in topics})

    def test_missing_optional_metadata(self):
        p = collect.normalize({'source':'MED','id':'1','title':'A &amp; B <i>study</i>'})
        self.assertEqual(p['title'], 'A & B study')
        self.assertEqual(p['abstract'], '')
        self.assertFalse(p['oa'])

    def test_normalize_captures_pub_types_and_classifies(self):
        p = collect.normalize({'source': 'MED', 'id': '1', 'pubYear': '2026',
            'title': 'A review of genetic code expansion in Escherichia coli',
            'abstractText': 'We review orthogonal translation with PylRS.',
            'pubTypeList': {'pubType': ['Review', 'Journal Article']}})
        self.assertEqual(p['pubTypes'], ['Review', 'Journal Article'])
        self.assertEqual(p['categories']['type'], ['review'])
        self.assertEqual(p['categories']['host'], ['ecoli'])
        self.assertEqual(p['categories']['synthetase'], ['pylrs'])

    def test_normalize_without_pub_types_falls_back_to_keywords(self):
        p = collect.normalize({'source': 'MED', 'id': '1', 'pubYear': '2026',
            'title': 'Genetic encoding of a new amino acid', 'abstractText': ''})
        self.assertEqual(p['pubTypes'], [])
        self.assertEqual(p['categories']['type'], ['research'])

    def test_normalize_classifies_with_the_given_topic_dimensions(self):
        p = collect.normalize({'source': 'MED', 'id': '1', 'pubYear': '2026',
            'title': 'Directed evolution of an enzyme by continuous evolution',
            'abstractText': 'Machine learning guides droplet screening.'},
            'directed-evolution')
        self.assertIn('evolution-method', p['categories'])
        self.assertIn('continuous', p['categories']['evolution-method'])
        self.assertNotIn('synthetase', p['categories'])

    def test_online_date_takes_precedence_over_imputed_issue_day(self):
        p = collect.normalize({'source':'MED', 'id':'1', 'pubYear':'2026',
            'electronicPublicationDate':'2026-09-07', 'firstPublicationDate':'2026-09-01',
            'journalInfo':{'dateOfPublication':'2026 Sep', 'printPublicationDate':'2026-09-01'}})
        self.assertEqual(p['publicationDate'], '2026-09-07')
        self.assertEqual(p['dateSource'], 'online')
        self.assertEqual(p['datePrecision'], 'day')
        self.assertEqual(p['printPublicationDate'], '2026-09')

    def test_month_and_year_dates_keep_actual_precision(self):
        for raw, expected, precision in [('2026 Sep', '2026-09', 'month'), ('2026', '2026', 'year')]:
            with self.subTest(raw=raw):
                p = collect.publication_dates({'pubYear':'2026', 'firstPublicationDate':'2026-01-01',
                    'journalInfo':{'dateOfPublication':raw, 'printPublicationDate':'2026-01-01'}})
                self.assertEqual(p['publicationDate'], expected)
                self.assertEqual(p['datePrecision'], precision)

    def test_original_print_day_is_retained(self):
        p = collect.publication_dates({'pubYear':'2026', 'journalInfo':{'dateOfPublication':'2026 Sep 7'}})
        self.assertEqual(p['publicationDate'], '2026-09-07')
        self.assertEqual(p['dateSource'], 'print')

    def test_invalid_dates_and_indexing_dates_are_not_publication_dates(self):
        for value in ('2026-02-30', '2026-13', '2026 Foo', '2026 Sep 31', '0000', '<script>'):
            with self.subTest(value=value):
                self.assertEqual(collect.publication_date(value), '')
        p = collect.publication_dates({'pubYear':'2026', 'dateOfCreation':'2026-09-17',
            'dateOfRevision':'2026-10-27', 'firstIndexDate':'2026-09-18', 'firstPublicationDate':'2026-01-01'})
        self.assertEqual(p['publicationDate'], '2026')
        self.assertEqual(p['datePrecision'], 'year')

    def test_unparseable_date_ranges_fall_back_to_year(self):
        p = collect.publication_dates({'pubYear':'2026', 'journalInfo':{'dateOfPublication':'2026 Sep-Oct'}})
        self.assertEqual(p['publicationDate'], '2026')

    def test_failed_refresh_keeps_last_successful_catalog_unchanged(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / 'data').mkdir()
            topics = [{'id':'gce-core', 'name':'GCE', 'query':'TITLE_ABS:"genetic code expansion"'}]
            (root / 'topics.json').write_text(json.dumps(topics), encoding='utf8')
            original = json.dumps({'updated':'2026-09-17', 'topics':{}})
            path = root / 'data/catalog.json'
            path.write_text(original, encoding='utf8')
            with patch('collect.ROOT',root), patch('sys.argv',['collect.py']), patch('collect.search',side_effect=RuntimeError('HTTP 503')), patch('builtins.print'):
                with self.assertRaisesRegex(RuntimeError,'existing catalog was kept unchanged'):
                    collect.main()
            self.assertEqual(path.read_text(encoding='utf8'), original)

    def test_pagination_terminates_on_repeated_cursor(self):
        response = json.dumps({'hitCount':1,'nextCursorMark':'same','resultList':{'result':[{'source':'MED','id':'1'}]}})
        with patch('collect.fetch', return_value=response):
            self.assertIsNone(collect.search('AUTH:test', cursor='same')['cursor'])

    def test_graphical_abstract_preferred_over_body_figure(self):
        xml = '<article xmlns:xlink="http://www.w3.org/1999/xlink"><fig><caption>Figure one</caption><graphic xlink:href="body.jpg"/></fig><abstract abstract-type="graphical"><graphic xlink:href="abstract.jpg"/></abstract></article>'
        page = '<img src="https://cdn.ncbi.nlm.nih.gov/pmc/blobs/a/body.jpg"><img src="https://cdn.ncbi.nlm.nih.gov/pmc/blobs/a/abstract.jpg">'
        with patch('collect.fetch', side_effect=[xml,page]):
            result = collect.figure('PMC123')
            self.assertEqual(result['kind'], '摘要图')
            self.assertTrue(result['url'].endswith('/abstract.jpg'))

    def test_pmcid_rejects_untrusted_path(self):
        with self.assertRaises(ValueError):
            collect.figure('../secret')

if __name__ == '__main__':
    unittest.main()
