# Copyright (c) 2026 Charles University, Faculty of Arts,
#                    Department of Linguistics
#
# This program is free software; you can redistribute it and/or
# modify it under the terms of the GNU General Public License
# as published by the Free Software Foundation; version 2
# dated June, 1991.
#
# This program is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
# GNU General Public License for more details.

import unittest

try:
    import plugins  # noqa: F401 (the same import order as in the app prevents a circular import)
    from search_backend.abstract import QUERY_LANG_MANATEE, QUERY_LANG_PANDO
    from search_backend.query_lang import struct_attr_filter_query, text_types_within
    IMPORT_ERROR = None
except ImportError as ex:
    IMPORT_ERROR = ex


class QueryLangTest(unittest.TestCase):

    def setUp(self):
        if IMPORT_ERROR:
            self.skipTest(str(IMPORT_ERROR))

    def test_text_types_pando(self):
        tt = {
            'doc.genre': ['fiction', 'poetry (old)'],
            '!doc.year': ['1990'],
            'text.title': {'regexp': 'The .*'},
            'doc.empty': [],
            'doc.q': ['a"b'],
        }
        self.assertEqual(
            text_types_within(None, tt, QUERY_LANG_PANDO),
            'within doc_genre="fiction|poetry \\(old\\)" within doc_year!="1990" within text_title="The .*" '
            'within doc_q="a\\"b"')
        self.assertEqual(text_types_within(None, {}, QUERY_LANG_PANDO), '')

    def test_text_types_manatee(self):
        tt = {'doc.genre': ['fiction', 'poetry'], 'doc.year': ['1990'], 'text.title': {'regexp': 'The .*'}}
        self.assertEqual(
            text_types_within(None, tt, QUERY_LANG_MANATEE),
            'within <doc (genre="fiction" | genre="poetry") & (year="1990") /> within <text title="The .*" />')
        self.assertEqual(text_types_within(None, {}, QUERY_LANG_MANATEE), '')

    def test_struct_attr_filter(self):
        self.assertEqual(
            struct_attr_filter_query('doc', 'genre', 'a.b', QUERY_LANG_PANDO), '[] within doc_genre="a\\.b"')
        self.assertEqual(
            struct_attr_filter_query('doc', 'genre', 'a.b', QUERY_LANG_MANATEE), '[] within <doc genre="a\\.b" />')


if __name__ == '__main__':
    unittest.main()
