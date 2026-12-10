import json
import tempfile
import unittest
from pathlib import Path

import build


class StaticBuildTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.source = Path(self.temporary.name) / 'source'
        self.source.mkdir()
        self.output = self.source / '_site'
        self.paper = {'id': 'DOI:10.1021/example', 'doi': '10.1021/example',
                      'title': 'A paper 图', 'abstract': 'The full abstract.',
                      'authors': 'Jie Wang', 'topics': ['gce-core'],
                      'figure': {'url': 'assets/publisher/example.png'}}
        self.topics = [{'id': 'gce-core', 'name': '遗传密码子拓展',
                        'query': 'TITLE_ABS:"genetic code expansion"'}]
        self.catalog = {'updated': '2026-11-02', 'crossrefUpdated': '2026-11-02T12:00:00Z',
                        'topics': {'gce-core': {'papers': [self.paper], 'total': 4,
                                                'complete': True,
                                                'query': 'TITLE_ABS:"genetic code expansion" AND FIRST_PDATE:[2025-12-07 TO 2026-12-07]'}}}
        self.write_json('topics.json', self.topics)
        self.write_json('categories.json', {'version': 2, 'unknownId': 'unknown',
                                            'unknownLabel': '未明确',
                                            'dimensions': [{'id': 'type', 'label': '文献类型',
                                                            'categories': [{'id': 'research', 'label': '研究论文'}]},
                                                           {'id': 'host', 'label': '宿主',
                                                            'categories': [{'id': 'ecoli', 'label': '大肠杆菌'}]},
                                                           {'id': 'synthetase', 'label': '合成酶体系',
                                                            'categories': [{'id': 'pylrs', 'label': 'PylRS'}]}],
                                            'topics': {'gce-core': ['type', 'host', 'synthetase']}})
        self.write_json('data/catalog.json', self.catalog)
        self.write_json('data/source-report.json', {'crossref': {'addedPapers': 1}})
        for name in ('index.html', 'app.js', 'style.css'):
            (self.source / name).write_text(name, encoding='utf8')
        image = self.source / 'assets/publisher/example.png'
        image.parent.mkdir(parents=True)
        image.write_bytes(b'original-image-bytes')

    def write_json(self, name, value):
        path = self.source / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding='utf8')

    def add_directed_evolution(self):
        """Add the directed-evolution topic to topics.json and the categories map."""
        self.topics.append({'id': 'directed-evolution', 'name': '蛋白质定向进化',
                            'query': 'TITLE_ABS:"directed evolution"'})
        self.write_json('topics.json', self.topics)
        categories = json.loads((self.source / 'categories.json').read_text(encoding='utf8'))
        categories['topics']['directed-evolution'] = ['type', 'host']
        self.write_json('categories.json', categories)

    def test_shards_keep_all_paper_data_and_index_keeps_only_entry_metadata(self):
        original = (self.source / 'data/catalog.json').read_bytes()
        stats = build.build_site(self.source, self.output)
        index = json.loads((self.output / 'data/catalog-index.json').read_text(encoding='utf8'))
        metadata = index['topics']['gce-core']
        self.assertNotIn('papers', metadata)
        self.assertEqual(metadata['paperCount'], 1)
        self.assertEqual(metadata['total'], 4)
        self.assertEqual(index['crossrefUpdated'], self.catalog['crossrefUpdated'])
        shard = self.output / metadata['file']
        self.assertEqual(json.loads(shard.read_text(encoding='utf8')), self.catalog['topics']['gce-core'])
        self.assertEqual(stats['shardBytes']['gce-core'], shard.stat().st_size)
        self.assertNotIn(b'\n', shard.read_bytes())
        self.assertEqual((self.output / 'data/catalog.json').read_bytes(), original)
        self.assertEqual((self.source / 'data/catalog.json').read_bytes(), original)

    def test_merged_all_shard_deduplicates_shared_papers(self):
        second = dict(self.paper, id='DOI:10.1021/second', doi='10.1021/second', topics=['directed-evolution'])
        self.catalog['topics']['directed-evolution'] = {'papers': [dict(self.paper), second], 'total': 2,
                                                        'complete': True, 'query': 'TITLE_ABS:"directed evolution"'}
        self.add_directed_evolution()
        self.write_json('data/catalog.json', self.catalog)
        build.build_site(self.source, self.output)
        merged = json.loads((self.output / 'data/topics/all.json').read_text(encoding='utf8'))
        self.assertEqual(len(merged['papers']), 2)
        self.assertEqual({p['doi'] for p in merged['papers']}, {'10.1021/example', '10.1021/second'})
        index = json.loads((self.output / 'data/catalog-index.json').read_text(encoding='utf8'))
        self.assertEqual(index['topics']['all']['paperCount'], 2)

    def test_public_files_and_assets_are_copied_unchanged_and_rebuild_is_supported(self):
        build.build_site(self.source, self.output)
        for name in build.PUBLIC_FILES + ('assets/publisher/example.png',):
            self.assertEqual((self.source / name).read_bytes(), (self.output / name).read_bytes())
        (self.source / 'app.js').write_text('new version', encoding='utf8')
        build.build_site(self.source, self.output)
        self.assertEqual((self.output / 'app.js').read_text(encoding='utf8'), 'new version')

    def test_paper_without_valid_topic_tags_blocks_publication_before_output_is_written(self):
        for topics in ([], ['unknown-topic'], 'gce-core', None):
            with self.subTest(topics=topics):
                self.paper['topics'] = topics
                self.write_json('data/catalog.json', self.catalog)
                with self.assertRaisesRegex(ValueError, 'valid topic tags'):
                    build.build_site(self.source, self.output)
                self.assertFalse(self.output.exists())

    def test_invalid_slug_duplicate_config_id_or_missing_query_is_rejected(self):
        for tid in ('../outside', 'A-Core', 'gce/core', 'gce\\core', 'gce-core.json', ''):
            with self.subTest(tid=tid):
                self.write_json('topics.json', [{**self.topics[0], 'id': tid}])
                with self.assertRaisesRegex(ValueError, 'Invalid topic id'):
                    build.build_site(self.source, self.output)
                self.assertFalse(self.output.exists())
        self.write_json('topics.json', self.topics * 2)
        with self.assertRaisesRegex(ValueError, 'Duplicate topic id'):
            build.build_site(self.source, self.output)
        self.write_json('topics.json', [{**self.topics[0], 'query': ''}])
        with self.assertRaisesRegex(ValueError, 'missing its Europe PMC query'):
            build.build_site(self.source, self.output)

    def test_mismatched_catalog_membership_is_rejected(self):
        self.catalog['topics']['unexpected'] = self.catalog['topics']['gce-core']
        self.write_json('data/catalog.json', self.catalog)
        with self.assertRaisesRegex(ValueError, 'must match exactly'):
            build.build_site(self.source, self.output)
        self.assertFalse(self.output.exists())

    def test_output_cannot_overwrite_source_or_source_data(self):
        for output in (self.source, self.source.parent, self.source / 'data', self.source / 'assets/out'):
            with self.subTest(output=output), self.assertRaises(ValueError):
                build.build_site(self.source, output)

    def test_paper_categories_must_use_its_own_topic_dimensions(self):
        # A gce-core-only dimension value on a directed-evolution paper is rejected.
        self.paper['categories'] = {'type': ['research'], 'host': ['ecoli']}
        de_paper = dict(self.paper, topics=['directed-evolution'],
                        categories={'type': ['research'], 'host': ['ecoli'], 'synthetase': ['pylrs']})
        self.catalog['topics']['directed-evolution'] = {'papers': [de_paper],
                                                        'total': 1, 'complete': True,
                                                        'query': 'TITLE_ABS:"directed evolution"'}
        self.add_directed_evolution()
        self.write_json('data/catalog.json', self.catalog)
        with self.assertRaisesRegex(ValueError, 'unknown category value'):
            build.build_site(self.source, self.output)
        self.assertFalse(self.output.exists())

    def test_paper_categories_with_another_topic_dimensions_pass_when_configured(self):
        # The same paper validates once its categories stay inside its own topic's set.
        self.paper['categories'] = {'type': ['research'], 'host': ['ecoli']}
        self.catalog['topics']['directed-evolution'] = {'papers': [dict(self.paper, topics=['directed-evolution'])],
                                                        'total': 1, 'complete': True,
                                                        'query': 'TITLE_ABS:"directed evolution"'}
        self.add_directed_evolution()
        self.write_json('data/catalog.json', self.catalog)
        build.build_site(self.source, self.output)
        shard = json.loads((self.output / 'data/topics/directed-evolution.json').read_text(encoding='utf8'))
        self.assertEqual(shard['papers'][0]['categories'], {'type': ['research'], 'host': ['ecoli']})

    def test_category_topics_must_match_configured_topics(self):
        self.write_json('categories.json', {'version': 2, 'unknownId': 'unknown',
                                            'unknownLabel': '未明确',
                                            'dimensions': [{'id': 'type', 'label': '文献类型',
                                                            'categories': [{'id': 'research', 'label': '研究论文'}]}],
                                            'topics': {'gce-core': ['type'], 'other': ['type']}})
        with self.assertRaisesRegex(ValueError, 'Category topics must match'):
            build.build_site(self.source, self.output)
        self.assertFalse(self.output.exists())


if __name__ == '__main__':
    unittest.main()
