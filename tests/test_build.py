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
        self.write_json('categories.json', {'version': 1, 'topic': 'gce-core', 'unknownId': 'unknown',
                                            'unknownLabel': '未明确',
                                            'dimensions': [{'id': 'type', 'label': '文献类型',
                                                            'categories': [{'id': 'research', 'label': '研究论文'}]}]})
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
        self.topics.append({'id': 'directed-evolution', 'name': '蛋白质定向进化',
                            'query': 'TITLE_ABS:"directed evolution"'})
        self.write_json('topics.json', self.topics)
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


if __name__ == '__main__':
    unittest.main()
