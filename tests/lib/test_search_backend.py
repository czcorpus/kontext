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
from unittest import mock

import search_backend
import settings
from action.errors import UserReadableException
from search_backend import (
    BACKEND_FQS, BACKEND_MANATEE, BACKEND_PANDO, IncompatibleBackendsError, UnsupportedBackendFeature,
    backend_for_corpus, backend_id_for_corpus, backend_type, default_backend_id, get_backend,
    manatee_backend_id, require_same_backend)
from search_backend.abstract import (
    BackendCapabilities, CollService, ConcordanceService, DetailService, FreqService,
    KeywordsService, SubcorpusService, TextTypesService, WordlistService)

SECT = 'search_backends'


def run(coro):
    return asyncio.run(coro)


class SearchBackendResolutionTest(unittest.TestCase):

    def setUp(self):
        self._orig = settings._conf.get(SECT), settings._meta.get(SECT)
        settings._conf.pop(SECT, None)
        settings._meta.pop(SECT, None)
        search_backend.reset()
        self._assignments = {}

        async def assignment(corpus_id):
            return self._assignments.get(corpus_id)

        self._patch = mock.patch.object(search_backend, '_corparch_assignment', assignment)
        self._patch.start()

    def tearDown(self):
        self._patch.stop()
        for store, orig in zip((settings._conf, settings._meta), self._orig):
            if orig is None:
                store.pop(SECT, None)
            else:
                store[SECT] = orig
        search_backend.reset()

    def _set_backends(self, *items):
        settings._conf.setdefault(SECT, {})['backends'] = tuple(None for _ in items)
        settings._meta.setdefault(SECT, {})['backends'] = tuple(items)

    def test_no_config_means_manatee(self):
        self.assertEqual(run(backend_id_for_corpus('syn2020')), BACKEND_MANATEE)
        self.assertEqual(run(backend_for_corpus('syn2020')).ident, BACKEND_MANATEE)
        self.assertEqual(manatee_backend_id(), BACKEND_MANATEE)

    def test_corparch_assignment(self):
        self._set_backends(
            dict(id='legacy', type='manatee'),
            dict(id='pando1', type='fqs', url='http://localhost:8787'),
            dict(id='pando2', type='pando', url='http://localhost:8765', timeout_secs='10'))
        self._assignments.update(ud_cs='pando1', susanne='pando2')
        self.assertEqual(default_backend_id(), 'legacy')
        self.assertEqual(run(backend_id_for_corpus('syn2020')), 'legacy')
        self.assertEqual(run(backend_id_for_corpus('ud_cs')), 'pando1')
        self.assertEqual(backend_type('pando1'), BACKEND_FQS)
        self.assertEqual(backend_type('pando2'), BACKEND_PANDO)
        b1, b2 = get_backend('pando1'), get_backend('pando2')
        self.assertEqual((b1.ident, b1.backend_type), ('pando1', BACKEND_FQS))
        self.assertEqual((b2.ident, b2.backend_type), ('pando2', BACKEND_PANDO))
        self.assertIsNot(b1.client, b2.client)
        self.assertEqual(b2.client._target('susanne'), ('http://localhost:8765', False))
        self.assertEqual(get_backend('legacy').backend_type, BACKEND_MANATEE)
        self.assertEqual(manatee_backend_id(), 'legacy')

    def test_mquery_instance(self):
        self._set_backends(dict(id='mq', type='mquery', url='http://localhost:8082', conc_cache_ttl='10m'))
        b = get_backend('mq')
        self.assertEqual((b.ident, b.backend_type), ('mq', 'mquery'))
        self.assertEqual(b.client.conf.conc_cache_ttl, '10m')
        self.assertTrue(b.capabilities.freqs)
        self.assertTrue(b.capabilities.wordlist)
        self.assertTrue(b.capabilities.keywords)
        self.assertIsInstance(b.keywords, KeywordsService)

    def test_per_installation(self):
        self._set_backends(dict(id='pando', type='fqs', url='http://localhost:8787'))
        settings.set(SECT, 'default', 'pando')
        self._assignments.update(intercorp_en='manatee')
        self.assertEqual(run(backend_id_for_corpus('syn2020')), 'pando')
        self.assertEqual(run(backend_id_for_corpus('intercorp_en')), BACKEND_MANATEE)  # implicit instance

    def test_invalid_config(self):
        self._set_backends(dict(id='x', type='foo'))
        with self.assertRaises(ValueError):
            get_backend('x')
        search_backend.reset()
        self._set_backends(dict(id='a', type='manatee'), dict(id='b', type='manatee'))
        with self.assertRaises(ValueError):
            get_backend('a')
        search_backend.reset()
        self._set_backends(dict(id='a', type='fqs'))
        with self.assertRaises(ValueError):  # missing URL
            get_backend('a')

    def test_require_same_backend(self):
        self._set_backends(dict(id='pando', type='fqs', url='http://localhost:8787'))
        self._assignments.update(a_fqs='pando', b_fqs='pando')
        self.assertEqual(run(require_same_backend('a_fqs', 'b_fqs')), 'pando')
        self.assertEqual(run(require_same_backend('x', 'y', None)), BACKEND_MANATEE)
        with self.assertRaises(IncompatibleBackendsError):
            run(require_same_backend('a_fqs', 'x'))

    def test_unknown_backend(self):
        with self.assertRaises(UnsupportedBackendFeature):
            get_backend('foo')
        with self.assertRaises(UnsupportedBackendFeature):
            backend_type('foo')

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
        self.assertEqual(conf['type'], BACKEND_MANATEE)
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
