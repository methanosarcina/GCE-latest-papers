import unittest
from unittest.mock import MagicMock, patch
from enrich import canonical, check_image

class EnrichmentTests(unittest.TestCase):
    def image_response(self, payload, content_type):
        response=MagicMock()
        response.__enter__.return_value=response
        response.headers={'Content-Type':content_type}
        response.read.return_value=payload
        return response

    def test_image_check_uses_bounded_get_for_public_image_hosts(self):
        for payload, content_type in ((b'\x89PNG\r\n\x1a\nimage', 'image/png'),
                                      (b'\xff\xd8\xffimage', 'image/jpeg')):
            with self.subTest(content_type=content_type):
                response=self.image_response(payload,content_type)
                with patch('enrich.urllib.request.urlopen',return_value=response) as opened:
                    self.assertTrue(check_image('https://lab.edu/figure'))
                self.assertEqual(opened.call_args.args[0].get_method(),'GET')
                response.read.assert_called_once_with(512)

    def test_image_check_rejects_html_even_with_image_content_type(self):
        for content_type in ('text/html','image/png'):
            with self.subTest(content_type=content_type):
                response=self.image_response(b'<!-- challenge -->\n<!DOCTYPE html><html>Verify access</html>',content_type)
                with patch('enrich.urllib.request.urlopen',return_value=response):
                    self.assertFalse(check_image('https://lab.edu/figure'))

    def test_image_check_rejects_empty_responses(self):
        with patch('enrich.urllib.request.urlopen',return_value=self.image_response(b'','image/png')):
            self.assertFalse(check_image('https://lab.edu/figure'))

    def test_doi_normalization(self):
        self.assertEqual(canonical('https://doi.org/10.1021/JACS.7B04159?download=1'),'10.1021/jacs.7b04159')

    def test_official_nature_research_article_url_identifies_doi(self):
        for url, doi in (
            ('https://www.nature.com/articles/s41467-024-50005-9','10.1038/s41467-024-50005-9'),
            ('https://nature.com/articles/s41586-019-1188-1/?ref=group#Abs1','10.1038/s41586-019-1188-1'),
        ):
            with self.subTest(url=url):
                self.assertEqual(canonical(url),doi)

    def test_nature_conversion_requires_official_host_and_exact_article_path(self):
        invalid=(
            'http://www.nature.com/articles/s41467-024-50005-9',
            'https://nature.com.evil.test/articles/s41467-024-50005-9',
            'https://www.nature.com@evil.test/articles/s41467-024-50005-9',
            'https://user@www.nature.com/articles/s41467-024-50005-9',
            'https://www.nature.com:1234/articles/s41467-024-50005-9',
            'https://www.nature.com/research/articles/s41467-024-50005-9',
            'https://www.nature.com/articles/s41467-024-50005-9/figures/1',
            'https://www.nature.com/articles/d41586-019-01394-1',
            'https://www.nature.com/articles/not-a-research-paper',
            'https://www.nature.com/articles/s41467-24-50005-9',
            'https://www.nature.com/articles/',
            'https://www.nature.com/',
        )
        for url in invalid:
            with self.subTest(url=url):
                self.assertEqual(canonical(url),'')

    def test_literal_doi_parsing_keeps_precedence_over_nature_conversion(self):
        self.assertEqual(canonical('https://www.nature.com/articles/10.1038/nchembio.2528'),
                         '10.1038/nchembio.2528')

    def test_doi_preserves_balanced_parentheses(self):
        self.assertEqual(canonical('https://doi.org/10.1234/paper(2020)'), '10.1234/paper(2020)')
        self.assertEqual(canonical('(10.1234/paper).'), '10.1234/paper')

if __name__=='__main__':unittest.main()
