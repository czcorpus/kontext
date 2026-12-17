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
import unittest
import unittest.mock
from types import SimpleNamespace

import plugins  # noqa: F401 (the same import order as in the app prevents a circular import)

from search_backend.abstract import UnsupportedBackendFeature
from search_backend.mquery.client import (
    MQueryClient, MQueryError, MQueryQueryError, MQuerySubcAuxDataError)
from search_backend.mquery.colls import coll_window
from search_backend.mquery.conc import MQueryConcordance, translate_ops, translate_sort
from search_backend.mquery.freqs import kontext_values, translate_freq_crit
from action.argmapping.subcorpus import (
    CreateSubcorpusArgs, CreateSubcorpusRawCQLArgs, CreateSubcorpusWithinArgs)
from action.errors import UserReadableException
from search_backend.mquery.conc import MQueryConcordanceService
from search_backend.mquery.corpus import MQueryCorpusInfo, MQueryKCorpus, MQueryKSubcorpus
from conclib.freq import dispersion_bins
from search_backend.mquery.detail import MQueryDetailService
from search_backend.mquery.freqs import MQueryFreqService
from search_backend.mquery.subcorpus import creation_request
from search_backend.mquery.keywords import keywords_lines, keywords_request
from search_backend.mquery.wordlist import wordlist_items, wordlist_request

INFO = {
    'corpus': {
        'data': {
            'corpname': 'susanne', 'size': 150426,
            'attrList': [{'name': 'word', 'size': 16447}, {'name': 'tag', 'size': 420}],
            'structList': [{'name': 'doc', 'size': 149}],
        }
    }
}

REGISTRY = {
    'NAME': 'Susanne', 'ATTRLIST': 'word,lemma,tag', 'STRUCTLIST': 'doc,p',
    'STRUCTATTRLIST': 'doc.file,doc.n', 'DEFAULTATTR': 'lemma', 'FULLREF': 'doc.file,doc.n',
    'word.MULTISEP': ',',
}


class MQueryCorpusTest(unittest.TestCase):

    def setUp(self):
        self.corp = MQueryKCorpus('susanne', MQueryCorpusInfo(INFO, REGISTRY), backend_id='mq')

    def test_conf(self):
        self.assertEqual(self.corp.get_conf('FULLREF'), 'doc.file,doc.n')
        self.assertEqual(self.corp.get_conf('SUBCORPATTRS'), '')
        self.assertEqual(self.corp.get_conf('PATH'), '')
        self.assertEqual(self.corp.human_readable_corpname, 'Susanne')
        self.assertEqual(self.corp.backend_id, 'mq')

    def test_attrs_and_sizes(self):
        self.assertEqual(self.corp.get_posattrs(), ['word', 'lemma', 'tag'])
        self.assertEqual(self.corp.get_structs(), ['doc', 'p'])
        self.assertEqual(self.corp.get_structattrs(), ['doc.file', 'doc.n'])
        self.assertEqual(self.corp.size, 150426)
        self.assertEqual(self.corp.get_posattr_size('tag'), 420)
        self.assertEqual(self.corp.get_struct_size('doc'), 149)
        self.assertEqual(self.corp.get_struct_size('p'), 0)


class MQueryOpsTest(unittest.TestCase):

    def setUp(self):
        self.corp = MQueryKCorpus('susanne', MQueryCorpusInfo(INFO, REGISTRY))

    def test_initial_query(self):
        self.assertEqual(
            translate_ops(['aword,[lemma="the"]'], self.corp),
            [{'op': 'query', 'q': '[lemma="the"]', 'defaultAttr': 'word'}])
        self.assertEqual(
            translate_ops(['q[tag="NN.*"]'], self.corp),
            [{'op': 'query', 'q': '[tag="NN.*"]', 'defaultAttr': 'lemma'}])

    def test_chain(self):
        ops = translate_ops([
            'aword,[lemma="the"]', 'p1 1 1 [tag="NN.*"]', 'N-3<0 -1<0 -1 [word="of"]', 's word/i 1<0 tag/r 0~0>0',
            'r250', 'f', 'D', 'Fdoc', 'x1'], self.corp)
        self.assertEqual(ops[1:], [
            {'op': 'filter', 'positive': True, 'from': '1', 'to': '1', 'q': '[tag="NN.*"]'},
            {'op': 'filter', 'positive': False, 'from': '-3<0', 'to': '-1<0', 'q': '[word="of"]', 'rank': -1,
             'excludeKwic': True},
            {'op': 'sort', 'levels': [
                {'attr': 'word', 'ctx': '1<0', 'ignoreCase': True},
                {'attr': 'tag', 'ctx': '0~0>0', 'retrograde': True}]},
            {'op': 'sample', 'size': 250},
            {'op': 'shuffle', 'seed': ops[5]['seed']},
            {'op': 'removeNested'},
            {'op': 'firstInStruct', 'struct': 'doc'},
            {'op': 'swapKwicColl', 'coll': 1},
        ])

    def test_filter_aligned(self):
        self.assertEqual(
            translate_ops(['aword,[lemma="pes"]', 'Xintercorp_v16_en'], self.corp)[1],
            {'op': 'filterAligned', 'corpus': 'intercorp_v16_en'})

    def test_switch_aligned(self):
        ops = translate_ops(['aword,[lemma="pes"]', 'x-intercorp_v16_en', 'p0 0 1 [word="dog"]'], self.corp)
        self.assertEqual(ops[1], {'op': 'switchAligned', 'corpus': 'intercorp_v16_en'})
        self.assertEqual(ops[2]['q'], '[word="dog"]')
        conc = MQueryConcordance(self.corp, ['aword,[]', 'x-intercorp_v16_en'], ops[:2], 10)
        self.assertTrue(conc.switches_corpus)
        self.assertFalse(MQueryConcordance(self.corp, ['aword,[]'], ops[:1], 10).switches_corpus)

    def test_shuffle_seed_is_deterministic(self):
        q = ['aword,[]', 'f']
        self.assertEqual(translate_ops(q, self.corp)[1]['seed'], translate_ops(q, self.corp)[1]['seed'])
        self.assertNotEqual(
            translate_ops(q, self.corp)[1]['seed'], translate_ops(['aword,[tag="X"]', 'f'], self.corp)[1]['seed'])

    def test_unsupported(self):
        for q in (['aword,[]', 'g1'], ['aword,[]', 's*gdex'],
                  ['aword,[]', 'sword/e 0'], ['R[]'], []):
            with self.assertRaises(UnsupportedBackendFeature, msg=str(q)):
                translate_ops(q, self.corp)

    def test_sort(self):
        self.assertEqual(translate_sort('word 0'), [{'attr': 'word', 'ctx': '0'}])
        with self.assertRaises(UnsupportedBackendFeature):
            translate_sort('word')


class MQueryFreqsCollsTest(unittest.TestCase):

    def test_freq_crit(self):
        self.assertEqual(
            translate_freq_crit('word/i 0~0>0 tag 1>0'),
            [{'attr': 'word', 'ctx': '0~0>0', 'ignoreCase': True}, {'attr': 'tag', 'ctx': '1>0'}])
        self.assertEqual(translate_freq_crit('doc.file'), [{'attr': 'doc.file', 'ctx': '0'}])
        with self.assertRaises(UnsupportedBackendFeature):
            translate_freq_crit('word/r 0')
        self.assertEqual(translate_freq_crit('word/e 0'), [{'attr': 'word', 'ctx': '0'}])

    def test_kontext_values(self):
        levels = translate_freq_crit('word -1<0 lemma 1>0~2>0')
        self.assertEqual(kontext_values(['a b', 'c d'], levels), ['a b', 'c  d'])

    def test_coll_window(self):
        self.assertEqual(coll_window(-3, 3), {'srchRangeType': 'both', 'srchLeft': 3, 'srchRight': 3})
        self.assertEqual(coll_window(-5, 0), {'srchRangeType': 'both', 'srchLeft': 5, 'srchRight': 0})
        self.assertEqual(coll_window(1, 2), {'srchRangeType': 'right', 'srchRight': 2})
        self.assertEqual(coll_window(-1, -1), {'srchRangeType': 'left', 'srchLeft': 1})
        self.assertEqual(coll_window(-4, -1), {'srchRangeType': 'left', 'srchLeft': 4})
        for w in ((3, -3), (0, 0), (2, 4), (-4, -2)):
            with self.assertRaises(UnsupportedBackendFeature, msg=str(w)):
                coll_window(*w)


class MQuerySubcorpusTest(unittest.TestCase):

    def setUp(self):
        self.corp = MQueryKCorpus('susanne', MQueryCorpusInfo(INFO, REGISTRY), backend_id='mq')

    def test_subcorpus(self):
        subc = MQueryKSubcorpus(self.corp, SimpleNamespace(id='abc123', size=4611, is_draft=False))
        self.assertEqual(subc.size, 150426)  # the whole corpus (as in Manatee)
        self.assertEqual(subc.search_size, 4611)
        self.assertEqual(subc.mquery_subcorpus, 'abc123')
        self.assertEqual(subc.cache_key, 'mquery:susanne/abc123')
        self.assertEqual(
            MQueryConcordanceService.request_base(subc, []), {'ops': [], 'subcorpus': 'abc123'})
        self.assertEqual(MQueryConcordanceService.request_base(self.corp, []), {'ops': []})

    def test_draft(self):
        subc = MQueryKSubcorpus(self.corp, SimpleNamespace(id='abc123', size=0, is_draft=True))
        self.assertIsNone(subc.mquery_subcorpus)
        self.assertEqual(subc.search_size, 150426)

    def test_creation_request(self):
        base = dict(corpname='susanne', subcname='x', description='', aligned_corpora=[])
        tt = CreateSubcorpusArgs(
            **base, form_type='tt-sel', text_types={'doc.file': ['A01']},
            text_types_cql='aword,[] within <doc file="A01" /> within <p n="1" />')
        self.assertEqual(
            creation_request(tt, [('doc', 'file="A01"')]), {'structure': 'doc', 'structQuery': 'file="A01"'})
        self.assertEqual(
            creation_request(tt, [('doc', 'file="A01"'), ('p', 'n="1"')]),
            {'q': '[] within <doc file="A01" /> within <p n="1" />'})
        within = CreateSubcorpusWithinArgs(
            **base, form_type='within', within=[
                dict(negated=False, structure_name='doc', attribute_cql='file="A01"'), None,
                dict(negated=True, structure_name='p', attribute_cql='n="1"')])
        self.assertEqual(
            creation_request(within, None), {'q': '[] within <doc file="A01" /> !within <p n="1" />'})
        cql = CreateSubcorpusRawCQLArgs(**base, form_type='cql', cql=' within <doc file="A01" /> ')
        self.assertEqual(creation_request(cql, None), {'q': '[] within <doc file="A01" />'})
        with self.assertRaises(UserReadableException):
            creation_request(CreateSubcorpusRawCQLArgs(**base, form_type='cql', cql=''), None)


class _FakeClient:

    def __init__(self, answer):
        self.answer = answer
        self.requests = []

    async def post(self, path, corpus_id, body):
        self.requests.append((path, corpus_id, body))
        return self.answer


class MQueryClientErrorsTest(unittest.TestCase):

    @staticmethod
    def _process(status, body):
        async def text():
            return body
        return asyncio.run(MQueryClient._process(
            SimpleNamespace(status=status, text=text, url='http://localhost/freqs-ml/susanne')))

    def test_subc_aux_data_error(self):
        with self.assertLogs('search_backend.mquery.client', 'ERROR'):
            with self.assertRaises(MQuerySubcAuxDataError) as cm:
                self._process(500, '{"error": "failed to prepare data", "code": "subcAuxDataError"}')
        self.assertIsInstance(cm.exception, UserReadableException)
        self.assertEqual((cm.exception.code, cm.exception.status), (500, 500))
        self.assertIn('Failed to prepare subcorpus data', str(cm.exception))

    def test_other_errors(self):
        with self.assertRaises(MQueryError) as cm:
            self._process(500, '{"error": "FileAccessError", "code": 500}')
        self.assertNotIsInstance(cm.exception, UserReadableException)
        with self.assertRaises(MQueryQueryError):
            self._process(400, '{"error": "syntax error", "code": "querySyntax", "opIndex": 0}')


class MQueryDetailTest(unittest.TestCase):

    def setUp(self):
        self.corp = MQueryKCorpus('susanne', MQueryCorpusInfo(INFO, REGISTRY), backend_id='mq')

    def test_detail_context(self):
        client = _FakeClient({'regions': [
            ['a', '{}', ' b', '{}'], ['b', '{}'], ['b', '{}', ' c', '{}', '</p>', 'strc'], ['b', '{}'], ['b', '{}']]})
        ans = asyncio.run(MQueryDetailService(client).detail_context(
            self.corp, 1, detail_left_ctx=1, detail_right_ctx=1, attrs=['word'], structs='p'))
        self.assertEqual(client.requests, [('/corp-regions', 'susanne', {
            'attrs': ['word'], 'structs': ['p'], 'regions': [[0, 2], [1, 2], [1, 3], [1, 2], [1, 2]],
            'refs': [], 'refsPos': 0})])
        self.assertEqual(ans['content'], [
            {'str': 'a', 'class': ''}, {'str': 'b', 'class': 'coll'}, {'str': 'c', 'class': ''},
            {'str': '</p>', 'class': 'strc'}])
        self.assertEqual(ans['expand_left_args'], {'pos': 1, 'detail_left_ctx': 61, 'detail_right_ctx': 1})

    def test_full_ref(self):
        client = _FakeClient({'regions': [], 'refs': {'doc.file': 'A01', 'doc.n': '1'}})
        with unittest.mock.patch('settings.get', return_value=None):
            ans = asyncio.run(MQueryDetailService(client).full_ref(self.corp, 5))
        self.assertEqual(client.requests[0][2]['refs'], ['doc.file', 'doc.n'])
        self.assertEqual(client.requests[0][2]['refsPos'], 5)
        self.assertEqual(ans['doc_file'], 'A01')
        self.assertEqual(ans['Refs'], [{'name': 'doc.file', 'val': 'A01'}, {'name': 'doc.n', 'val': '1'}])

    def test_matching_structattr(self):
        client = _FakeClient({'concSize': 7, 'items': [{'values': ['b']}, {'values': ['a']}]})
        ans = asyncio.run(MQueryDetailService(client).matching_structattr(self.corp, 'doc', 'file', 'A"1', 'n'))
        self.assertEqual(ans, (['a', 'b'], 7, 7))
        body = client.requests[0][2]
        self.assertEqual(body['ops'], [{'op': 'query', 'q': '<doc file="A\\"1">[]'}])
        self.assertEqual(body['levels'], [{'attr': 'doc.n', 'ctx': '0'}])


class MQueryDispersionTest(unittest.TestCase):

    def test_dispersion_bins(self):
        # Manatee's Concordance::distribution "beginnings" of [lemma="jury"] in susanne (10 bins, 31 lines)
        bins = dispersion_bins([1, 24, 25, 0, 27, 0, 0, 0, 0, 28], 31)
        self.assertEqual([b.freq for b in bins], [23, 1, 2, 0, 1, 0, 0, 0, 0, 3])
        self.assertEqual((bins[0].start, bins[0].position, bins[0].end), (0, 5, 10))

    def test_dispersion_request(self):
        corp = MQueryKCorpus('susanne', MQueryCorpusInfo(INFO, REGISTRY), backend_id='mq')
        client = _FakeClient({'begs': [1, 24, 25, 0, 27, 0, 0, 0, 0, 28], 'freqs': [], 'concSize': 31})
        conc = SimpleNamespace(corp=corp, ops=[{'op': 'query', 'q': '[lemma="jury"]'}])
        bins = asyncio.run(MQueryFreqService(client, None).dispersion(conc, 10))
        self.assertEqual(client.requests, [('/conc-distribution', 'susanne', {
            'ops': [{'op': 'query', 'q': '[lemma="jury"]'}], 'resolution': 10})])
        self.assertEqual(sum(b.freq for b in bins), 30)


class _RoutingFakeClient:
    """
    A fake MQuery client with answers per endpoint; an answer can be an exception
    or a list of answers (consumed one by one)
    """

    def __init__(self, answers):
        self.answers = answers
        self.requests = []

    async def post(self, path, corpus_id, body):
        self.requests.append((path, corpus_id, dict(body)))
        ans = self.answers[path]
        if isinstance(ans, list):
            ans = ans.pop(0)
        if isinstance(ans, Exception):
            raise ans
        return ans


def _no_async_calc():
    from search_backend.mquery.client import MQueryError
    return MQueryError('no asynchronous calculation of the concordance found', 404)


class MQueryArfTest(unittest.TestCase):

    def test_calc_status_arf(self):
        from search_backend.mquery.conc import MQueryConcordanceService
        corp = MQueryKCorpus('susanne', MQueryCorpusInfo(INFO, REGISTRY), backend_id='mq')
        client = _RoutingFakeClient({
            '/conc-calc-status': _no_async_calc(),
            '/term-frequency': {'total': 31, 'arf': 6.487, 'ipm': 206.081}})
        status = asyncio.run(MQueryConcordanceService(client).get_calc_status(corp, ['aword,[lemma="jury"]'], 0))
        self.assertEqual([r[0] for r in client.requests], ['/conc-calc-status', '/term-frequency'])
        self.assertTrue(status.finished)
        self.assertEqual((status.concsize, status.arf), (31, 6.49))

    def test_fetch_arf(self):
        corp = MQueryKCorpus('susanne', MQueryCorpusInfo(INFO, REGISTRY), backend_id='mq')
        client = _FakeClient({'total': 31, 'arf': 6.487})
        conc = SimpleNamespace(corp=corp, ops=[{'op': 'query', 'q': '[lemma="jury"]'}])
        self.assertEqual(asyncio.run(MQueryConcordanceService(client).fetch_arf(conc)), 6.487)
        self.assertEqual(client.requests[0][2], {'ops': [{'op': 'query', 'q': '[lemma="jury"]'}]})


class MQueryWordlistTest(unittest.TestCase):

    def setUp(self):
        self.corp = MQueryKCorpus('susanne', MQueryCorpusInfo(INFO, REGISTRY), backend_id='mq')

    @staticmethod
    def _form(**kw):
        from action.argmapping.wordlist import WordlistFormArgs
        form = WordlistFormArgs(corpname='susanne', wlattr='word', wlpat=' th.* ', wlminfreq=3)
        for k, v in kw.items():
            setattr(form, k, v)
        return form

    def test_request(self):
        form = self._form(pfilter_words=['the'], nfilter_words=['that'], include_nonwords=False, wlnums='arf')
        self.assertEqual(wordlist_request(self.corp, form), {
            'attr': 'word', 'pattern': 'th.*', 'sortBy': 'arf', 'minFreq': 3, 'excludeNonWords': True,
            'include': ['the'], 'exclude': ['that'], 'complete': True})
        subc = MQueryKSubcorpus(self.corp, SimpleNamespace(id='abc123', size=10, is_draft=False))
        self.assertEqual(wordlist_request(subc, self._form(include_nonwords=True))['subcorpus'], 'abc123')
        self.assertFalse(wordlist_request(subc, self._form(include_nonwords=True))['excludeNonWords'])

    def test_unsupported(self):
        with self.assertRaises(UnsupportedBackendFeature):
            wordlist_request(self.corp, self._form(wlattr='doc.file'))
        with self.assertRaises(UnsupportedBackendFeature):
            wordlist_request(self.corp, self._form(wlnums='doc sizes'))

    def test_items(self):
        items = [{'value': 'the', 'freq': 650.8563842773438}, {'value': 'a', 'freq': 3.0}]
        self.assertEqual(wordlist_items(self._form(wlnums='arf'), items), [('the', 650.9), ('a', 3.0)])
        self.assertEqual(wordlist_items(self._form(wlnums='frq'), items), [('the', 650), ('a', 3)])


class MQueryKeywordsTest(unittest.TestCase):

    def setUp(self):
        self.corp = MQueryKCorpus('susanne', MQueryCorpusInfo(INFO, REGISTRY), backend_id='mq')

    @staticmethod
    def _form(**kw):
        from action.argmapping.keywords import KeywordsFormArgs
        form = KeywordsFormArgs(
            corpname='susanne', ref_corpname='susanne', wlattr='word', wlpat=' .* ', wlminfreq=3, wlmaxfreq=0,
            include_nonwords=False, score_type='din', filter_type='logL', filter_min_value='3.84',
            filter_max_value=None)
        for k, v in kw.items():
            setattr(form, k, v)
        return form

    def test_request(self):
        subc = MQueryKSubcorpus(self.corp, SimpleNamespace(id='abc123', size=10, is_draft=False))
        self.assertEqual(keywords_request(subc, self.corp, self._form(), 1000, True), {
            'refCorpus': 'susanne', 'attr': 'word', 'pattern': '.*', 'minFreq': 3, 'maxFreq': 0,
            'excludeNonWords': True, 'maxItems': 1000, 'subcorpus': 'abc123', 'scoreType': 'din',
            'filterType': 'logL', 'filterMin': 3.84, 'filterMax': None})
        ans = keywords_request(self.corp, subc, self._form(score_type='foo', filter_type=None), 10, True)
        self.assertEqual(ans['refSubcorpus'], 'abc123')
        self.assertNotIn('scoreType', ans)
        self.assertNotIn('filterType', ans)
        ans = keywords_request(self.corp, self.corp, self._form(include_nonwords=True), 10, False)
        self.assertFalse(ans['excludeNonWords'])
        self.assertNotIn('scoreType', ans)
        self.assertNotIn('filterType', ans)

    def test_unsupported(self):
        with self.assertRaises(UnsupportedBackendFeature):
            keywords_request(self.corp, self.corp, self._form(wlattr='doc.file'), 10, True)
        with self.assertRaises(UnsupportedBackendFeature):
            keywords_request(self.corp, self.corp, self._form(wlnums='arf'), 10, True)

    def test_lines(self):
        items = [
            {'value': 'New_York-x', 'freq1': 12.0, 'freq2': 0.0, 'relFreq1': 321.6543212, 'relFreq2': 0.0,
             'score': 322.6543212, 'logL': None, 'chi2': 35.1234567, 'din': 100.0}]
        line = keywords_lines(items, True)[0]
        self.assertEqual(
            (line.item, line.query, line.frq1, line.frq2, line.rel_frq1, line.score, line.logL, line.chi2, line.din),
            ('New York', '[term("New_York-x")]', 12, 0, 321.65432, 322.654, None, 35.123, 100.0))
        line = keywords_lines(items, False)[0]
        self.assertFalse(hasattr(line, 'logL'))
        self.assertEqual(line.score, 322.654)


class MQueryAlignedKwicTest(unittest.TestCase):

    @staticmethod
    def _line(word, pos):
        return dict(pos=pos, kwiclen=1, left=['a', '{}'], kwic=[f' {word}', '{col0 coll}'], right=['b', '{}'], refs=[])

    def test_add_aligns(self):
        from kwiclib import KwicLinesArgs
        from kwiclib.common import KwicPageData
        from search_backend.mquery.kwic import MQueryKwic
        cs = MQueryKCorpus('ic_cs', MQueryCorpusInfo(INFO, dict(REGISTRY, NAME='Czech')), backend_id='mq')
        en = MQueryKCorpus('ic_en', MQueryCorpusInfo(INFO, dict(REGISTRY, NAME='English')), backend_id='mq')
        de = MQueryKCorpus('ic_de', MQueryCorpusInfo(INFO, REGISTRY), backend_id='mq')
        merged = {c: [('word', True)] for c in ('ic_cs', 'ic_en', 'ic_de')}
        kwic = MQueryKwic(cs, SimpleNamespace(orig_corp=cs), merged, None)
        kwic._in_conc = ['ic_en']
        # the second aligned corpus has a missing translation at the end
        kwic._aligned_prefetched = {'ic_en': [self._line('dog', 10), self._line('dogs', 20)],
                                    'ic_de': [self._line('Hund', 5)]}
        result = KwicPageData()
        result.Lines = [dict(linenum=0), dict(linenum=1)]
        kwic.add_aligns(result, KwicLinesArgs(alignlist=[en, de], fromline=0, toline=2))
        self.assertEqual(result.KWICCorps, ['ic_en', 'ic_cs'])
        self.assertEqual(result.CorporaColumns, [
            dict(n='ic_cs', label='Czech'), dict(n='ic_en', label='English'), dict(n='ic_de', label='Susanne')])
        self.assertEqual([a[0]['Kwic'][0]['str'] for a in (result.Lines[0]['Align'], result.Lines[1]['Align'])],
                         ['dog', 'dogs'])
        self.assertEqual(result.Lines[0]['Align'][1]['Kwic'][0]['str'], 'Hund')
        self.assertEqual(result.Lines[1]['Align'][1]['Kwic'], [])  # (an empty cell)

    def test_kwicpage_switched_main_corpus(self):
        from kwiclib import Kwic, KwicLinesArgs
        from search_backend.mquery.kwic import MQueryKwic
        cs = MQueryKCorpus('ic_cs', MQueryCorpusInfo(INFO, REGISTRY), backend_id='mq')
        en = MQueryKCorpus('ic_en', MQueryCorpusInfo(INFO, REGISTRY), backend_id='mq')
        calls = []

        class Service:
            async def fetch_kwic_page_ext(self, conc, fromline, toline, view, aligned_corpus=None):
                calls.append((aligned_corpus, view['attrs']))
                return [], []

        args = SimpleNamespace(create_kwicline_args=lambda **kw: KwicLinesArgs(
            alignlist=[en], fromline=0, toline=2, attrs='word,lemma'))
        for switched, expected in ((False, None), (True, 'ic_cs')):
            calls.clear()
            conc = SimpleNamespace(orig_corp=cs, switches_corpus=switched, finished=lambda: False)
            kwic = MQueryKwic(cs, conc, {}, Service())
            with unittest.mock.patch.object(Kwic, 'kwicpage', new=unittest.mock.AsyncMock(return_value='page')):
                self.assertEqual(asyncio.run(kwic.kwicpage(args)), 'page')
            # main lines (of the original corpus) + the aligned corpus not in the concordance (word only)
            self.assertEqual(calls, [(expected, 'word,lemma'), ('ic_en', 'word')])


if __name__ == '__main__':
    unittest.main()


class MQueryAsyncConcTest(unittest.TestCase):

    Q = ['aword,[lemma="jury"]']

    def setUp(self):
        self.corp = MQueryKCorpus('susanne', MQueryCorpusInfo(INFO, REGISTRY), backend_id='mq')

    def test_get_conc_async(self):
        client = _RoutingFakeClient({'/concordance': {'concSize': 120, 'finished': False, 'lines': [{}]}})
        conc = asyncio.run(MQueryConcordanceService(client).get_conc(
            self.corp, 1, self.Q, fromp=2, pagesize=20, asnc=1))
        self.assertFalse(conc.finished())
        self.assertEqual(conc.size(), 120)
        body = client.requests[0][2]
        self.assertEqual(body['async'], 1)
        # the page 2 must be available
        self.assertEqual((body['rowsOffset'], body['maxRows']), (39, 1))

    def test_get_conc_async_small_conc(self):
        from search_backend.mquery.client import MQueryQueryError
        client = _RoutingFakeClient({'/concordance': [
            MQueryQueryError('invalid rows range', 400, {'code': 400, 'error': 'invalid rows range'}),
            {'concSize': 7, 'finished': True, 'lines': [{}]}]})
        conc = asyncio.run(MQueryConcordanceService(client).get_conc(
            self.corp, 1, self.Q, fromp=1, pagesize=20, asnc=1))
        self.assertTrue(conc.finished())
        self.assertEqual(conc.size(), 7)
        self.assertEqual([r[2]['rowsOffset'] for r in client.requests], [19, 0])

    def test_get_conc_async_query_error(self):
        from search_backend.mquery.client import MQueryQueryError
        client = _RoutingFakeClient({'/concordance': MQueryQueryError(
            'syntax error', 400, {'opIndex': 0, 'code': 'cqlSyntaxError', 'error': 'syntax error'})})
        with self.assertRaises(MQueryQueryError):
            asyncio.run(MQueryConcordanceService(client).get_conc(
                self.corp, 1, self.Q, fromp=1, pagesize=20, asnc=1))
        self.assertEqual(len(client.requests), 1)

    def test_get_conc_chain_is_sync(self):
        client = _RoutingFakeClient({'/concordance': {'concSize': 10, 'lines': []}})
        conc = asyncio.run(MQueryConcordanceService(client).get_conc(
            self.corp, 1, self.Q + ['D'], fromp=1, pagesize=20, asnc=1))
        self.assertTrue(conc.finished())
        self.assertNotIn('async', client.requests[0][2])

    def test_calc_status_running(self):
        client = _RoutingFakeClient({
            '/conc-calc-status': {'finished': False, 'concSize': 1000, 'fullSize': 1000}})
        status = asyncio.run(MQueryConcordanceService(client).get_calc_status(self.corp, self.Q, 0))
        self.assertFalse(status.finished)
        self.assertEqual((status.concsize, status.fullsize, status.arf), (1000, 1000, None))
        self.assertEqual(len(client.requests), 1)  # no (blocking) size/ARF request

    def test_calc_status_failed(self):
        from search_backend.mquery.client import MQueryError
        client = _RoutingFakeClient({
            '/conc-calc-status': {'finished': True, 'concSize': 0, 'fullSize': 0, 'error': 'time limit'}})
        with self.assertRaises(MQueryError):
            asyncio.run(MQueryConcordanceService(client).get_calc_status(self.corp, self.Q, 0))

    def test_calc_status_of_chain(self):
        client = _RoutingFakeClient({'/term-frequency': {'total': 5, 'arf': 1.0}})
        status = asyncio.run(MQueryConcordanceService(client).get_calc_status(self.corp, self.Q + ['D'], 0))
        self.assertTrue(status.finished)
        self.assertEqual([r[0] for r in client.requests], ['/term-frequency'])

    def _stored_size(self, answers, q):
        client = _RoutingFakeClient(answers)
        size = asyncio.run(MQueryConcordanceService(client).get_stored_size(self.corp, q, 0))
        return size, [r[0] for r in client.requests]

    def test_stored_size_does_not_wait_for_running_calc(self):
        for curr_size in (0, 1000):
            size, paths = self._stored_size(
                {'/conc-calc-status': {'finished': False, 'concSize': curr_size, 'fullSize': curr_size}}, self.Q)
            self.assertEqual(size, (curr_size, curr_size))
            self.assertEqual(paths, ['/conc-calc-status'])

    def test_stored_size_of_chain_with_running_base(self):
        size, paths = self._stored_size(
            {'/conc-calc-status': {'finished': False, 'concSize': 1000, 'fullSize': 1000}}, self.Q + ['D'])
        self.assertEqual(size, (None, None))
        self.assertEqual(paths, ['/conc-calc-status'])

    def test_stored_size_finished_calc(self):
        answers = {
            '/conc-calc-status': {'finished': True, 'concSize': 1000, 'fullSize': 1000},
            '/concordance': {'concSize': 70, 'lines': []}}
        self.assertEqual(self._stored_size(answers, self.Q), ((1000, 1000), ['/conc-calc-status']))
        self.assertEqual(
            self._stored_size(answers, self.Q + ['D']), ((70, 70), ['/conc-calc-status', '/concordance']))

    def test_stored_size_failed_calc(self):
        size, paths = self._stored_size(
            {'/conc-calc-status': {'finished': True, 'concSize': 0, 'fullSize': 0, 'error': 'time limit'}}, self.Q)
        self.assertEqual(size, (None, None))
        self.assertEqual(paths, ['/conc-calc-status'])

    def test_stored_size_no_async_calc(self):
        size, paths = self._stored_size(
            {'/conc-calc-status': _no_async_calc(), '/concordance': {'concSize': 31, 'lines': []}}, self.Q)
        self.assertEqual(size, (31, 31))
        self.assertEqual(paths, ['/conc-calc-status', '/concordance'])

    def test_kwic_page_of_unfinished_conc(self):
        view = dict(left='-5', right='5', attrs='word', ctxattrs='word', structs='', refs='')
        for finished in (False, True):
            client = _RoutingFakeClient({'/concordance': {'lines': [{}, {}], 'concSize': 500}})
            service = MQueryConcordanceService(client)
            conc = MQueryConcordance(
                self.corp, self.Q, [{'op': 'query', 'q': '[lemma="jury"]'}], 500, finished=finished)
            asyncio.run(service.fetch_kwic_page(conc, 0, 2, view))
            self.assertEqual('async' in client.requests[0][2], not finished)
