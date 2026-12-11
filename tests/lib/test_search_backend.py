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

import settings
from action.errors import UserReadableException
from search_backend import (
    BACKEND_FQS, BACKEND_MANATEE, IncompatibleBackendsError, UnsupportedBackendFeature, backend_for_corpus,
    backend_id_for_corpus, get_backend, require_same_backend)
from search_backend.abstract import (
    BackendCapabilities, CollService, ConcordanceService, DetailService, FreqService,
    KeywordsService, SubcorpusService, TextTypesService, WordlistService)

SECT = 'search_backends'


class SearchBackendResolutionTest(unittest.TestCase):

    def setUp(self):
        self._orig = settings._conf.get(SECT)
        settings._conf.pop(SECT, None)

    def tearDown(self):
        if self._orig is None:
            settings._conf.pop(SECT, None)
        else:
            settings._conf[SECT] = self._orig

    def test_no_config_means_manatee(self):
        self.assertEqual(backend_id_for_corpus('syn2020'), BACKEND_MANATEE)
        self.assertEqual(backend_for_corpus('syn2020').ident, BACKEND_MANATEE)

    def test_exceptions_to_default(self):
        settings.set(SECT, 'default', BACKEND_MANATEE)
        settings.set(SECT, 'fqs_corpora', ['ud_cs', 'syn2020'])
        self.assertEqual(backend_id_for_corpus('syn2020'), BACKEND_FQS)
        self.assertEqual(backend_id_for_corpus('susanne'), BACKEND_MANATEE)

    def test_single_item_list(self):
        # a list with a single <item> is parsed as a scalar
        settings.set(SECT, 'fqs_corpora', 'ud_cs')
        self.assertEqual(backend_id_for_corpus('ud_cs'), BACKEND_FQS)
        self.assertEqual(backend_id_for_corpus('ud_c'), BACKEND_MANATEE)

    def test_per_installation(self):
        settings.set(SECT, 'default', BACKEND_FQS)
        settings.set(SECT, 'manatee_corpora', ['intercorp_en'])
        self.assertEqual(backend_id_for_corpus('syn2020'), BACKEND_FQS)
        self.assertEqual(backend_id_for_corpus('intercorp_en'), BACKEND_MANATEE)

    def test_require_same_backend(self):
        settings.set(SECT, 'fqs_corpora', ['a_fqs', 'b_fqs'])
        self.assertEqual(require_same_backend('a_fqs', 'b_fqs'), BACKEND_FQS)
        self.assertEqual(require_same_backend('x', 'y', None), BACKEND_MANATEE)
        with self.assertRaises(IncompatibleBackendsError):
            require_same_backend('a_fqs', 'x')

    def test_unknown_backend(self):
        with self.assertRaises(UnsupportedBackendFeature):
            get_backend('foo')

    def test_errors_are_user_readable(self):
        self.assertTrue(issubclass(UnsupportedBackendFeature, UserReadableException))
        self.assertTrue(issubclass(IncompatibleBackendsError, UserReadableException))
        self.assertEqual(IncompatibleBackendsError('x').code, 422)


class BackendCapabilitiesTest(unittest.TestCase):

    def test_manatee_supports_everything(self):
        backend = get_backend(BACKEND_MANATEE)
        for feat in ('freqs', 'collocations', 'wordlist', 'keywords', 'subcorpora', 'aligned_corpora'):
            backend.require(feat)  # must not raise
        for op in ('aword,[]', 's word/i 0', 'p0 0 1 []', 'D', 'F', 'r250', 'x-corp', 'Xcorp'):
            self.assertTrue(backend.capabilities.supports_conc_op(op))

    def test_require_missing(self):
        caps = BackendCapabilities(keywords=False, conc_ops=frozenset('qa'))
        self.assertFalse(caps.supports_conc_op('D'))
        self.assertTrue(caps.supports_conc_op('aword,[]'))

    def test_client_export(self):
        conf = get_backend(BACKEND_MANATEE).export_client_conf()
        self.assertEqual(conf['ident'], BACKEND_MANATEE)
        self.assertIsInstance(conf['capabilities']['conc_ops'], list)
        self.assertTrue(conf['capabilities']['keywords'])


class ManateeConcordanceServiceTest(unittest.TestCase):

    def test_conc_service(self):
        svc = get_backend(BACKEND_MANATEE).conc
        self.assertIsInstance(svc, ConcordanceService)

    def test_analytics_services(self):
        backend = get_backend(BACKEND_MANATEE)
        self.assertIsInstance(backend.freqs, FreqService)
        self.assertIsInstance(backend.colls, CollService)
        self.assertIsInstance(backend.detail, DetailService)
        self.assertIsInstance(backend.texttypes, TextTypesService)
        self.assertIsInstance(backend.subcorpora, SubcorpusService)
        self.assertIsInstance(backend.wordlist, WordlistService)
        self.assertIsInstance(backend.keywords, KeywordsService)

    def test_kwic_implements_abstract(self):
        try:
            import plugins  # noqa: F401 (the same import order as in the app prevents a circular import)
            from conclib.empty import InitialConc
            from corplib.fallback import EmptyCorpus
            from kwiclib.common import AbstractKwic
        except ImportError as ex:  # e.g. Manatee not installed
            self.skipTest(str(ex))
        corp = EmptyCorpus('foo')
        kwic = get_backend(BACKEND_MANATEE).conc.kwic(corp, InitialConc(corp), {})
        self.assertIsInstance(kwic, AbstractKwic)
        self.assertEqual(asyncio.run(kwic.get_sort_idx(q=['aword,[]'])), [])


if __name__ == '__main__':
    unittest.main()
