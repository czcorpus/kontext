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

import asyncio
import base64
import hashlib
import hmac
import json
import unittest

try:
    import plugins  # noqa: F401 (the same import order as in the app prevents a circular import)
    from search_backend.fqs.client import PandoClient, PandoQueryError, make_jwt
    from search_backend.fqs.conc import (
        UnsupportedConcOperation, translate_filter, translate_ops, translate_sort)
    from search_backend.fqs.corpus import FqsKCorpus, FqsKSubcorpus, PandoCorpusInfo
    from search_backend.fqs.subcorpus import pando_definition
    from corplib.subcorpus import SubcorpusRecord
    from search_backend.fqs.colls import MEASURES, coll_window
    from search_backend.fqs.detail import FqsDetailService
    from search_backend.fqs.freqs import translate_freq_crit
    from search_backend.abstract import UnsupportedBackendFeature
    from search_backend.fqs.kwic import KwicViewLines
    from search_backend.fqs.texttypes import FqsTextTypesService
    IMPORT_ERROR = None
except ImportError as ex:  # e.g. Manatee not installed (kwiclib)
    IMPORT_ERROR = ex

INFO = {
    'size': 1000,
    'attributes': [{'name': 'form', 'vocab': 100}, {'name': 'lemma', 'vocab': 80}, {'name': 'tag', 'vocab': 10}],
    'structures': [
        {'name': 'doc', 'regions': 3, 'region_attrs': [{'name': 'id', 'vocab': 3}, {'name': 'year', 'vocab': 2}]},
        {'name': 's', 'regions': 0, 'region_attrs': []},
        {'name': 'p', 'regions': 10, 'region_attrs': []},
    ],
}


class FqsBackendTest(unittest.TestCase):

    def setUp(self):
        if IMPORT_ERROR:
            self.skipTest(str(IMPORT_ERROR))
        self.corp = FqsKCorpus('foo', PandoCorpusInfo(INFO))

    def test_corpus_info(self):
        self.assertEqual(self.corp.size, 1000)
        self.assertEqual(self.corp.get_posattrs(), ['word', 'lemma', 'tag'])
        self.assertEqual(self.corp.get_structs(), ['doc', 'p'])  # empty structures are omitted
        self.assertEqual(self.corp.get_structattrs(), ['doc.id', 'doc.year'])
        self.assertEqual(self.corp.get_conf('ATTRLIST'), 'word,lemma,tag')
        self.assertEqual(self.corp.get_conf('DEFAULTATTR'), 'word')
        self.assertEqual(self.corp.get_conf('FULLREF'), 'doc.id,doc.year')
        self.assertEqual(self.corp.get_conf('UNKNOWN_KEY'), '')
        self.assertEqual(self.corp.get_posattr_size('word'), 100)
        self.assertEqual(self.corp.backend_id, 'fqs')

    def test_sort(self):
        cases = [
            ('word/i 1>0', 'sort A by form %c on matchend[1]..matchend[1]'),
            ('word/ -1<0~-3<0', 'sort A by form on match[-1]..match[-3]'),
            ('lemma/ir 0<0~0>0', 'sort A by lemma %cr on match..matchend'),
            ('doc.id/ -1<0', 'sort A by doc_id on match[-1]..match[-1]'),
            ('tag/', 'sort A by tag'),
        ]
        for crit, expected in cases:
            self.assertEqual(translate_sort(crit, self.corp), expected, crit)
        for crit in ('word/i 1>0 lemma/ 0<0', 'word/ -1<1'):
            with self.assertRaises(UnsupportedConcOperation, msg=crit):
                translate_sort(crit, self.corp)

    def test_filter(self):
        cases = [
            ('p-5 5 1 [tag="A.*"]', ('F1 = [tag="A.*"]', 'filter A by F1 on match[-5]..matchend[5]')),
            ('n-1 -1 1 [word="of"]', ('F1 = [word="of"]', 'filter A not by F1 on match[-1]..match[-1]')),
            ('p0 0 1 [lemma="x"]', ('F1 = [lemma="x"]', 'filter A by F1 on match..matchend')),
            ('p1 3 1 [tag="N.*"]', ('F1 = [tag="N.*"]', 'filter A by F1 on matchend[1]..matchend[3]')),
            ('P-5 5 -1 [lemma="x"]',
             ('F1 = [lemma="x"]', 'filter A by F1 on match[-5]..matchend[5] rank -1 excluding match')),
            ('N-2 2 1 [] []', ('F1 = [] []', 'filter A not by F1 on match[-2]..matchend[2] excluding match')),
        ]
        for op, expected in cases:
            self.assertEqual(translate_filter(op, 'F1'), expected, op)
        with self.assertRaises(UnsupportedConcOperation):
            translate_filter('p-1:s 1:s 1 [tag="A.*"]', 'F1')

    def test_ops(self):
        recipe = translate_ops(['aword,[lemma="x"]'], self.corp)
        self.assertTrue(recipe.is_plain_query)
        self.assertEqual(recipe.default_attr, 'word')
        self.assertEqual(recipe.request_base(), {'dialect': 'pando-cql', 'default_attr': 'word'})
        q = ['q[lemma="x"]', 'p-1 -1 1 [tag="J.*"]', 'sword/i 1>0', 'r100', 'f']
        recipe = translate_ops(q, self.corp)
        program = recipe.program('size A')
        self.assertTrue(program.startswith(
            'A = [lemma="x"]; F1 = [tag="J.*"]; filter A by F1 on match[-1]..match[-1]; '
            'sort A by form %c on matchend[1]..matchend[1]; sample A 100 seed '))
        self.assertIn('; shuffle A seed ', program)
        self.assertTrue(program.endswith('; size A'))
        # random operations must be reproducible (all pages of a concordance)
        self.assertEqual(program, translate_ops(q, self.corp).program('size A'))
        for q in (['Fdoc'], ['q[]', 'D'], ['q[]', 'Fdoc'], ['q[]', 'x-foo'], ['q[]', 'g1']):
            with self.assertRaises(UnsupportedConcOperation, msg=str(q)):
                translate_ops(q, self.corp)

    def test_query_language(self):
        from search_backend.fqs import client_conf_from_params
        self.assertEqual(self.corp.query_language, 'pando-cql')
        self.assertEqual(client_conf_from_params('x', 'fqs', {'url': 'http://a'}).query_language, 'pando-cql')
        conf = client_conf_from_params('x', 'fqs', {'url': 'http://a', 'query_language': 'manatee-cql'})
        self.assertEqual(conf.query_language, 'manatee-cql')
        with self.assertRaises(ValueError):
            client_conf_from_params('x', 'fqs', {'url': 'http://a', 'query_language': 'pmltq'})
        corp = FqsKCorpus('foo', PandoCorpusInfo(INFO), query_language='manatee-cql')
        self.assertEqual(translate_ops(['q[lemma="x"]'], corp).request_base(), {'dialect': 'manatee-cql'})
        # a subcorpus inherits the language of its corpus
        subc = FqsKSubcorpus(corp, None, None)
        self.assertEqual(subc.query_language, 'manatee-cql')

    def test_kwic_view_lines(self):
        lines = KwicViewLines([
            {'pos': 27, 'kwiclen': 1, 'ctxbeg': 22, 'linegroup': 0, 'refs': ['A01'],
             'left': ['a b', '{}'], 'kwic': [' jury', '{col0 coll}'], 'right': [' c', '{}']}])
        self.assertTrue(lines.nextline())
        self.assertEqual(
            (lines.get_pos(), lines.get_kwiclen(), lines.get_ctxbeg(), lines.get_linegroup(), lines.get_ref_list()),
            (27, 1, 22, 0, ['A01']))
        self.assertEqual(lines.get_kwic(), [' jury', '{col0 coll}'])
        self.assertFalse(lines.nextline())

    def test_texttypes(self):
        class StubClient:
            def __init__(self):
                self.calls = []

            async def post(self, corpus, path, body, user_id=None):
                self.calls.append(('POST', body['cql']))
                if body['cql'].startswith('show values'):
                    return {'values': [{'value': 'b', 'count': 2}, {'value': 'a', 'count': 1}]}
                return {'rows': [{'key': 'a', 'count': 10}, {'key': 'b', 'count': 20}]}

        client = StubClient()
        svc = FqsTextTypesService(client)
        ans = asyncio.run(svc.values(self.corp, 'doc.id,doc.year', 2))
        self.assertEqual(
            [[(a['name'], [v['v'] for v in a.get('Values', [])]) for a in line['Line']] for line in ans],
            [[('doc.id', [])], [('doc.year', ['a', 'b'])]])  # doc.id has 3 values > maxlistsize => text box
        self.assertEqual(client.calls, [('POST', 'show values doc_year')])
        freq = svc.norms_calc(self.corp, 'doc', 'freq')
        tokens = svc.norms_calc(self.corp, 'doc', 'tokens')
        self.assertEqual(asyncio.run(freq.compute_norm('year', 'b')), 2)
        self.assertEqual(asyncio.run(tokens.compute_norm('year', 'b')), 20)
        self.assertEqual(client.calls[-1], ('POST', 'A = []; count A by doc_year'))

    def test_detail(self):
        class StubClient:
            def __init__(self):
                self.calls = []

            async def get(self, corpus, path, params=None, user_id=None):
                self.calls.append(params)
                pos, left, right = params['pos'], params['left'], params['right']
                ans = {
                    'left': ' '.join(f'w{i}' for i in range(pos - left, pos)),
                    'match': f'w{pos}',
                    'right': ' '.join(f'w{i}' for i in range(pos + 1, pos + 1 + right))}
                if params.get('regions'):
                    ans['regions'] = {'doc': {'id': 'd1'}}
                return ans

            async def post(self, corpus, path, body, user_id=None):
                self.calls.append(body['cql'])
                return {'rows': [{'key': 'b', 'count': 2}, {'key': 'a', 'count': 1}]}

        client = StubClient()
        svc = FqsDetailService(client)
        ans = asyncio.run(svc.detail_context(self.corp, 10, hitlen=1, detail_left_ctx=2, detail_right_ctx=3))
        self.assertEqual(ans['content'], [
            {'str': 'w8 w9', 'class': ''}, {'str': 'w10', 'class': 'coll'}, {'str': 'w11 w12 w13', 'class': ''}])
        self.assertEqual(ans['expand_left_args'], {'pos': 10, 'detail_left_ctx': 62, 'detail_right_ctx': 3})
        ans = asyncio.run(svc.detail_context(self.corp, 1, hitlen=3, detail_left_ctx=5, detail_right_ctx=1))
        self.assertEqual(ans['content'], [
            {'str': 'w0', 'class': ''}, {'str': 'w1 w2 w3', 'class': 'coll'}, {'str': 'w4', 'class': ''}])
        self.assertEqual(ans['expand_right_args'], {'pos': 1, 'hitlen': 3, 'detail_left_ctx': 1, 'detail_right_ctx': 61})
        ans = asyncio.run(svc.full_ref(self.corp, 5))
        self.assertEqual(ans['Refs'], [{'name': 'doc.id', 'val': 'd1'}, {'name': 'doc.year', 'val': ''}])
        self.assertEqual(ans['doc_id'], 'd1')
        ans = asyncio.run(svc.matching_structattr(self.corp, 'doc', 'year', '20"01', 'id'))
        self.assertEqual(ans, (['a', 'b'], 3, 3))
        self.assertEqual(client.calls[-1], 'A = <doc year="20\\"01">[]; count A by doc_id')

    def test_freq_crit(self):
        fields = translate_freq_crit('word/i 0~0>0', self.corp)
        self.assertEqual([(f.expr, f.is_range, f.is_struct) for f in fields], [('form %c on match..matchend', True, False)])
        fields = translate_freq_crit('lemma/ie -1<0 tag 1>0~3>0 doc.year 0', self.corp)
        self.assertEqual(
            [(f.attr, f.expr, f.is_range, f.is_struct) for f in fields],
            [('lemma', 'lemma %c on match[-1]..match[-1]', False, False),
             ('tag', 'tag on matchend[1]..matchend[3]', True, False),
             ('doc.year', 'doc_year', False, True)])
        self.assertEqual(translate_freq_crit('word 1', self.corp)[0].expr, 'form on match[1]..match[1]')
        with self.assertRaises(UnsupportedBackendFeature):
            translate_freq_crit('doc.year 1>0', self.corp)
        with self.assertRaises(UnsupportedBackendFeature):
            translate_freq_crit('doc 0', self.corp)  # structure numbers

    def test_colls(self):
        self.assertEqual(coll_window(-5, 5), (5, 5))
        self.assertEqual(coll_window(1, 3), (0, 3))
        self.assertEqual(coll_window(-2, -1), (2, 0))
        for args in ((2, 5), (-5, -2), (3, 1)):
            with self.assertRaises(UnsupportedBackendFeature):
                coll_window(*args)
        # values verified against Manatee (susanne, [lemma="jury"], 'Fulton': f_AB=3, f_A=14, f_B=31)
        expected = {'t': 1.73, 'm': 10.022, '3': 13.192, 'l': 36.679, 'd': 11.093}
        for code, value in expected.items():
            self.assertAlmostEqual(MEASURES[code](3, 14, 31, 150426), value, places=3)

    def test_fqs_query_adapter(self):
        body = PandoClient._fqs_query_body(
            {'query': '[]', 'dialect': 'manatee-cql', 'offset': 20, 'limit': 10, 'corpus': 'c'})
        self.assertEqual(body, {'query': '[]', 'language': 'manatee-cql', 'start': 20, 'size': 10, 'corpus': 'c'})
        result = {'hits': [], 'job_id': 'x'}
        self.assertEqual(PandoClient._unwrap_fqs_query({'ok': True, 'raw': {'done': {'result': result}}}), result)
        with self.assertRaises(PandoQueryError):
            PandoClient._unwrap_fqs_query({'raw': {'done': {'errors': [{'message': 'bad'}], 'result': {}}}})

    def test_jwt(self):
        token = make_jwt('s3cret', {'role': 'user', 'exp': 1})
        header, payload, sig = token.split('.')
        pad = lambda s: s + '=' * (-len(s) % 4)  # noqa: E731
        self.assertEqual(json.loads(base64.urlsafe_b64decode(pad(header))), {'alg': 'HS256', 'typ': 'JWT'})
        self.assertEqual(json.loads(base64.urlsafe_b64decode(pad(payload))), {'role': 'user', 'exp': 1})
        expected = hmac.new(b's3cret', f'{header}.{payload}'.encode(), hashlib.sha256).digest()
        self.assertEqual(base64.urlsafe_b64decode(pad(sig)), expected)


    def test_subcorpus_definition(self):
        self.assertIsNone(pando_definition())
        self.assertIsNone(pando_definition(text_types={'doc.genre': []}))
        self.assertEqual(
            pando_definition(text_types={'doc.genre': ['fiction', 'a "b" (1.2)'], '!doc.year': ['1990']}),
            r'r:<doc> :: r.doc_genre = "fiction|a \"b\" \(1\.2\)" & r.doc_year != "1990"')
        self.assertEqual(
            pando_definition(text_types={'doc.genre': ['fiction'], 'text.year': {'regexp': '19[0-9]+'}}),
            '(r:<doc> :: r.doc_genre = "fiction") & (r:<text> :: r.text_year = "19[0-9]+")')
        within = [
            {'negated': False, 'structure_name': 'doc', 'attribute_cql': 'genre="fiction"'},
            {'negated': False, 'structure_name': 's', 'attribute_cql': 'type="x"'},
            {'negated': True, 'structure_name': 'p', 'attribute_cql': 'id="3"'},
        ]
        self.assertEqual(
            pando_definition(within=within),
            '((MANATEE [] within <doc genre="fiction" />) & (MANATEE [] within <s type="x" />))'
            ' - (MANATEE [] within <p id="3" />)')
        self.assertEqual(
            pando_definition(within=within[2:]), '(MANATEE []) - (MANATEE [] within <p id="3" />)')
        self.assertEqual(pando_definition(within=within[:1]), 'MANATEE [] within <doc genre="fiction" />')
        self.assertEqual(pando_definition(cql=' within <doc id="1" /> '), 'MANATEE [] within <doc id="1" />')

    def test_subcorpus(self):
        record = SubcorpusRecord(
            id='abc', corpus_name='foo', name='my subc', user_id=1, author_id=1, author_fullname='A B', size=120,
            is_draft=False, created=None, public_description='', public_description_raw='', version=3,
            text_types={'doc.year': ['1990']})
        subc = FqsKSubcorpus(self.corp, record, pando_definition(text_types=record.text_types))
        self.assertEqual(subc.size, 120)
        self.assertEqual(subc.search_size, 120)
        self.assertEqual(subc.subcorpus_id, 'abc')
        self.assertEqual(subc.portable_ident, record)
        self.assertNotEqual(subc.cache_key, self.corp.cache_key)
        self.assertEqual(subc.get_conf('ATTRLIST'), 'word,lemma,tag')
        recipe = translate_ops(['aword,[lemma="x"]'], subc)
        self.assertFalse(recipe.is_plain_query)  # FQS's /query does not accept subcorpus definitions
        self.assertEqual(
            recipe.request_base()['subcorpus'],
            {'definition': 'r:<doc> :: r.doc_year = "1990"', 'mode': 'use', 'name': 'abc'})
        self.assertNotIn('subcorpus', translate_ops(['aword,[lemma="x"]'], self.corp).request_base())
        draft = FqsKSubcorpus(self.corp, record, None)
        self.assertIsNone(draft.pando_subcorpus)
        self.assertEqual(draft.size, 1000)


if __name__ == '__main__':
    unittest.main()
