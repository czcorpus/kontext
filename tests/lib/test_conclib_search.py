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

import plugins  # noqa: F401 (the same import order as in the app prevents a circular import)
from conclib import search
from conclib.empty import InitialConc


class GetConcTailOpsTest(unittest.TestCase):
    """
    Tests which operations of a chain get_conc applies to a concordance
    loaded from the cache (they must not be applied again).
    """

    Q = ('aword,[lemma="pes"]', 'p0 0 1 [tag="A.*"]', 's word/i 1<0', 'r100')

    def _get_conc(self, cached_ops: int):
        corp = mock.Mock()
        if cached_ops == 0:
            found = (0, InitialConc(corp))
        else:
            found = (cached_ops, mock.Mock(name=f'cached q[:{cached_ops}]'))
        fresh = mock.Mock(name='fresh q[:1]')
        tail_ops = mock.AsyncMock()
        with mock.patch.object(search, 'find_cached_conc_base', mock.AsyncMock(return_value=found)), \
                mock.patch.object(search, '_should_be_bg_query', return_value=False), \
                mock.patch.object(search, '_get_sync_conc_no_worker', mock.AsyncMock(return_value=fresh)), \
                mock.patch.object(search, 'GeneralWorker'), \
                mock.patch.object(search, 'perform_tail_ops', tail_ops):
            conc = asyncio.run(search.get_conc(corp, user_id=1, q=self.Q, asnc=0))
        tail_ops.assert_awaited_once()
        kw = tail_ops.await_args.kwargs
        self.assertIs(kw['base_conc'], conc)
        return conc, kw['calc_from'], fresh, found[1]

    def test_nothing_cached(self):
        conc, calc_from, fresh, _ = self._get_conc(0)
        self.assertIs(conc, fresh)
        self.assertEqual(calc_from, 1)

    def test_partially_cached(self):
        conc, calc_from, _, cached = self._get_conc(2)
        self.assertIs(conc, cached)
        self.assertEqual(calc_from, 2)  # q[:2] already applied

    def test_fully_cached(self):
        conc, calc_from, _, cached = self._get_conc(len(self.Q))
        self.assertIs(conc, cached)
        self.assertEqual(calc_from, len(self.Q))  # nothing to apply


if __name__ == '__main__':
    unittest.main()
