import unittest

import classify

TITLE = 'Genetic code expansion with a new orthogonal pair in Escherichia coli'
ABSTRACT = ('We developed a method for site-specific incorporation of a novel '
            'noncanonical amino acid using MjTyrRS, improving incorporation '
            'efficiency for protein imaging in mammalian cells.')


class ClassifierTests(unittest.TestCase):
    def test_pubtype_review_wins_over_keywords(self):
        result = classify.classify_paper(TITLE, ABSTRACT, ['Review'])
        self.assertEqual(result['type'], ['review'])

    def test_pubtype_research_article_and_opinion_types(self):
        self.assertEqual(classify.classify_paper('T', 'A', ['Research Article'])['type'], ['research'])
        self.assertEqual(classify.classify_paper('T', 'A', ['Journal Article'])['type'], ['research'])
        self.assertEqual(classify.classify_paper('T', 'A', ['Editorial'])['type'], ['opinion'])
        self.assertEqual(classify.classify_paper('T', 'A', ['Systematic Review'])['type'], ['review'])

    def test_pubtype_unknown_when_present_but_unmapped(self):
        self.assertEqual(classify.classify_paper('T', 'A', ['News'])['type'], ['unknown'])

    def test_type_keyword_fallback_without_pubtype(self):
        self.assertEqual(classify.classify_paper(
            'A review of genetic code expansion', 'Survey.', None)['type'], ['review'])
        self.assertEqual(classify.classify_paper(
            'A new method for amber suppression', 'We present a protocol.', None)['type'], ['method'])
        self.assertEqual(classify.classify_paper(
            'Perspective: the future of genetic code expansion', 'Views.', None)['type'], ['opinion'])
        # Crossref-style journal article with no signal defaults to research.
        self.assertEqual(classify.classify_paper(
            'Genetic encoding of a new amino acid', 'We show incorporation.', None)['type'], ['research'])

    def test_host_keywords_and_unknown(self):
        self.assertEqual(classify.classify_paper('In Escherichia coli', '', None)['host'], ['ecoli'])
        self.assertEqual(classify.classify_paper('E. coli ribosomes', '', None)['host'], ['ecoli'])
        self.assertEqual(classify.classify_paper('Saccharomyces cerevisiae', '', None)['host'], ['yeast'])
        self.assertEqual(classify.classify_paper('HEK293 cells', '', None)['host'], ['mammalian'])
        self.assertEqual(classify.classify_paper('Cell-free translation', '', None)['host'], ['other'])
        self.assertEqual(classify.classify_paper('A chemical study', '', None)['host'], ['unknown'])

    def test_host_word_boundaries_do_not_false_positive(self):
        # 'rat' must not match 'separate'; 'cho' is never used bare.
        self.assertEqual(classify.classify_paper('To separate proteins', '', None)['host'], ['unknown'])
        self.assertEqual(classify.classify_paper('A choice of hosts', '', None)['host'], ['unknown'])

    def test_synthetase_keywords_and_multi_label(self):
        self.assertEqual(classify.classify_paper('MjTyrRS evolution', '', None)['synthetase'], ['mjtyrrs'])
        self.assertEqual(classify.classify_paper('Pyrrolysyl-tRNA synthetase', '', None)['synthetase'], ['pylrs'])
        self.assertEqual(classify.classify_paper('Leucyl-tRNA synthetase engineering', '', None)['synthetase'],
                         ['other-aars'])
        self.assertEqual(classify.classify_paper('Two orthogonal pairs', '', None)['synthetase'], ['multi'])
        self.assertEqual(classify.classify_paper('MjTyrRS and PylRS compared', '', None)['synthetase'],
                         ['mjtyrrs', 'pylrs'])
        self.assertEqual(classify.classify_paper('A chemical study', '', None)['synthetase'], ['unknown'])

    def test_synthetase_word_boundaries_do_not_false_positive(self):
        # 'sers' is deliberately not a keyword: 'users' must not match.
        self.assertEqual(classify.classify_paper('For users of the system', '', None)['synthetase'],
                         ['unknown'])

    def test_nature_methodology_and_application(self):
        self.assertEqual(classify.classify_paper(
            'A general method for site-specific incorporation', '', None)['nature'], ['methodology'])
        self.assertEqual(classify.classify_paper(
            'Genetic code expansion for cancer therapy', '', None)['nature'], ['application'])
        self.assertEqual(classify.classify_paper(
            'A new approach enables cancer therapy', '', None)['nature'],
                         ['methodology', 'application'])
        self.assertEqual(classify.classify_paper(
            'Genetic encoding of backbone-constrained amino acids', '', None)['nature'], [])

    def test_innovation_dimensions(self):
        self.assertEqual(classify.classify_paper(
            'A novel noncanonical amino acid', '', None)['innovation'], ['new-ncaa'])
        self.assertEqual(classify.classify_paper(
            'A novel orthogonal pair', '', None)['innovation'], ['new-orthogonal'])
        self.assertEqual(classify.classify_paper(
            'Quadruplet codon decoding', '', None)['innovation'], ['new-strategy'])
        self.assertEqual(classify.classify_paper(
            'Improving incorporation efficiency and fidelity', '', None)['innovation'],
                         ['efficiency'])
        self.assertEqual(classify.classify_paper(
            'Genetic encoding of backbone-constrained amino acids', '', None)['innovation'], [])

    def test_application_dimensions(self):
        self.assertEqual(classify.classify_paper(
            'Optical control of protein function', '', None)['application'], ['protein-function'])
        self.assertEqual(classify.classify_paper(
            'Fluorescence imaging of proteins', '', None)['application'], ['imaging'])
        self.assertEqual(classify.classify_paper(
            'Antibody-drug conjugates for cancer therapy', '', None)['application'],
                         ['therapeutics'])
        self.assertEqual(classify.classify_paper(
            'Protein folding dynamics of the ribosome', '', None)['application'], ['basic-tools'])

    def test_full_example_is_multi_label(self):
        result = classify.classify_paper(TITLE, ABSTRACT, ['Research Article'])
        self.assertEqual(result['type'], ['research'])
        self.assertEqual(result['host'], ['ecoli', 'mammalian'])
        self.assertEqual(result['synthetase'], ['mjtyrrs', 'multi'])
        self.assertEqual(result['nature'], ['methodology'])
        self.assertEqual(result['innovation'], ['new-ncaa', 'new-orthogonal', 'efficiency'])
        self.assertEqual(result['application'], ['imaging'])

    def test_classify_record_reads_paper_fields(self):
        paper = {'title': TITLE, 'abstract': ABSTRACT, 'pubTypes': ['Research Article']}
        self.assertEqual(classify.classify_record(paper)['host'], ['ecoli', 'mammalian'])

    def test_classify_record_without_abstract_uses_title_only(self):
        paper = {'title': 'PylRS in Saccharomyces cerevisiae', 'abstract': ''}
        result = classify.classify_record(paper)
        self.assertEqual(result['host'], ['yeast'])
        self.assertEqual(result['synthetase'], ['pylrs'])

    def test_labels_for_maps_ids_to_chinese_labels(self):
        labels = classify.labels_for({'type': ['review'], 'host': ['unknown'], 'nature': []})
        self.assertEqual(labels['type'], ['综述'])
        self.assertEqual(labels['host'], ['未明确'])
        self.assertEqual(labels['nature'], [])

    def test_default_topic_is_gce_core_with_six_dimensions(self):
        result = classify.classify_paper(TITLE, ABSTRACT, ['Research Article'])
        self.assertEqual(sorted(result), ['application', 'host', 'innovation', 'nature',
                                         'synthetase', 'type'])

    def test_directed_evolution_uses_its_own_dimensions(self):
        result = classify.classify_paper(
            'Continuous evolution of a thermostable enzyme with machine learning',
            'We used phage-assisted continuous evolution and droplet microfluidics.',
            None, topic='directed-evolution')
        self.assertEqual(sorted(result), ['application', 'evolution-method', 'host',
                                         'innovation-de', 'nature', 'type'])
        self.assertIn('continuous', result['evolution-method'])
        self.assertIn('ml-computational', result['evolution-method'])
        self.assertNotIn('synthetase', result)
        self.assertNotIn('innovation', result)

    def test_enzyme_engineering_strategy_and_innovation(self):
        result = classify.classify_paper(
            'Rational design of an enzyme active site improves catalytic efficiency',
            'Computational design and directed evolution.', None, topic='enzyme-engineering')
        self.assertIn('rational', result['strategy'])
        self.assertIn('computational', result['strategy'])
        self.assertIn('directed-evolution', result['strategy'])
        self.assertIn('active-site', result['strategy'])
        self.assertIn('catalytic-efficiency', result['innovation-ee'])
        self.assertNotIn('synthetase', result)

    def test_ultrasound_prodrug_has_no_host_or_synthetase(self):
        result = classify.classify_paper(
            'Ultrasound-activated doxorubicin prodrug in liposomes for cancer immunotherapy',
            'Cavitation generates reactive oxygen species; targeted delivery to tumors.',
            None, topic='ultrasound-prodrug')
        self.assertEqual(sorted(result), ['application', 'mechanism', 'nature', 'payload', 'type'])
        self.assertIn('chemo', result['payload'])
        self.assertIn('immuno', result['payload'])
        self.assertIn('nanocarrier', result['mechanism'])
        self.assertIn('cavitation-ros', result['mechanism'])
        self.assertIn('targeted', result['mechanism'])

    def test_bare_pace_does_not_count_as_continuous_evolution(self):
        # 'pace' as a common word must not trigger the continuous-evolution
        # category; only the phage-assisted phrase does.
        result = classify.classify_paper(
            'The pace of enzyme evolution', '', None, topic='directed-evolution')
        self.assertEqual(result['evolution-method'], [])
        result = classify.classify_paper(
            'Phage-assisted continuous evolution', '', None, topic='directed-evolution')
        self.assertEqual(result['evolution-method'], ['continuous'])

    def test_unknown_topic_is_rejected(self):
        with self.assertRaises(ValueError):
            classify.classify_paper('T', 'A', None, topic='no-such-topic')

    def test_classify_record_uses_first_topic_tag(self):
        paper = {'title': 'Ultrasound-activated prodrug', 'abstract': 'Doxorubicin liposomes.',
                 'topics': ['ultrasound-prodrug']}
        result = classify.classify_record(paper)
        self.assertIn('payload', result)
        self.assertNotIn('host', result)


if __name__ == '__main__':
    unittest.main()
