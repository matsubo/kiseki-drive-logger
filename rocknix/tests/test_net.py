# Copyright (C) 2026 suisupokun. GPL-3.0-or-later with additional terms: see NOTICE.
"""Where a request may be sent on to. That nothing reaches another host is seen in test_update.py, with servers."""
from email.message import Message
import unittest
from urllib.error import HTTPError
from urllib.request import HTTPRedirectHandler, Request

import dm_net


class Redirects(unittest.TestCase):
    def test_only_to_the_same_host_and_never_without_https(self):
        handler = next(one for one in dm_net._opener().handlers if isinstance(one, HTTPRedirectHandler))
        asked = Request('https://site.example/v1/x', headers={'User-Agent': 'kiseki-linux'})
        for url, right in (('https://site.example/v1/y', True), ('http://site.example/v1/x', False), ('https://site.example:8443/', False),
                           ('https://site.example.other.example/', False), ('https://site.example@other.example/', False),
                           ('ftp://site.example/v1/x', False)):
            with self.subTest(url=url):
                if right:
                    self.assertEqual(handler.redirect_request(asked, None, 302, '', Message(), url).full_url, url)
                else:
                    with self.assertRaises(HTTPError):
                        handler.redirect_request(asked, None, 302, '', Message(), url)


if __name__ == '__main__':
    unittest.main()
