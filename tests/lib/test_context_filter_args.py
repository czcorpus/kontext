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
from action.argmapping.conc.filter import (
    ContextFilterArgsConv, FilterFormArgs, _FilterFormArgs, restore_empty_filter_form)


class ContextFilterArgsConvTest(unittest.TestCase):
    """
    Filters auto-generated from the query form context (required collocates)
    must be stored with their actual form values so they can be replayed.
    """

    def _convert(self, attrname, items, ctx, fctxtype):
        qf_args = mock.Mock()
        qf_args.data.curr_default_attr_values = {'susanne': 'word'}
        with mock.patch.object(FilterFormArgs, '_add_corpus_metadata', mock.AsyncMock()):
            ff_args = asyncio.run(ContextFilterArgsConv(None, qf_args)(
                'susanne', attrname, items, ctx, fctxtype))
        return ff_args.to_dict()

    def test_all(self):
        data = self._convert('lemma', ['dog'], (-5, 5, 1), 'all')
        self.assertEqual(data['query'], '[lemma="dog"]')
        self.assertEqual(data['query_type'], 'advanced')
        self.assertEqual(data['pnfilter'], 'P')
        self.assertFalse(data['inclkwic'])
        self.assertEqual(data['filfpos'], '-5')
        self.assertEqual(data['filtpos'], '5')
        self.assertEqual(data['filfl'], 'f')
        self.assertEqual(data['maincorp'], 'susanne')

    def test_any(self):
        data = self._convert('lemma', ['dog', 'cat'], (-3, 2, 1), 'any')
        self.assertEqual(data['query'], '[lemma="dog"] | [lemma="cat"]')
        self.assertEqual(data['pnfilter'], 'P')
        self.assertEqual(data['filfpos'], '-3')
        self.assertEqual(data['filtpos'], '2')

    def test_none(self):
        data = self._convert('tag', ['N.*'], (-1, 1, 1), 'none')
        self.assertEqual(data['query'], '[tag="N.*"]')
        self.assertEqual(data['pnfilter'], 'N')


class RestoreEmptyFilterFormTest(unittest.TestCase):
    """
    Records stored before the ContextFilterArgsConv fix have default (empty) form
    values; they are restored from the raw operation.
    """

    def test_restores_broken_record(self):
        broken = _FilterFormArgs(maincorp='susanne').to_dict()
        data = restore_empty_filter_form(broken, 'P-5 5 1 [lemma="dog"]')
        self.assertEqual(data['query'], '[lemma="dog"]')
        self.assertEqual(data['query_type'], 'advanced')
        self.assertEqual(data['pnfilter'], 'P')
        self.assertFalse(data['inclkwic'])
        self.assertEqual(data['filfpos'], '-5')
        self.assertEqual(data['filtpos'], '5')
        self.assertEqual(data['filfpos_unit'], '')
        self.assertEqual(data['maincorp'], 'susanne')

    def test_keeps_valid_record(self):
        valid = _FilterFormArgs(maincorp='susanne', query='[word="x"]').to_dict()
        self.assertIs(restore_empty_filter_form(valid, 'p0 0 1 [word="y"]'), valid)

    def test_ignores_other_forms_and_bad_ops(self):
        sort = {'form_type': 'sort'}
        self.assertIs(restore_empty_filter_form(sort, 'sword/ 0'), sort)
        broken = _FilterFormArgs().to_dict()
        self.assertIs(restore_empty_filter_form(broken, 'not a filter'), broken)
        self.assertIs(restore_empty_filter_form(broken, None), broken)


if __name__ == '__main__':
    unittest.main()
