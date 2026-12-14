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

# You should have received a copy of the GNU General Public License
# along with this program; if not, write to the Free Software
# Foundation, Inc., 51 Franklin Street, Fifth Floor, Boston, MA
# 02110-1301, USA.

"""
Word lists of corpora served by MQuery.

MQuery's /word-list (POST, "complete" mode) calculates a word list the same way
as KonText does with Manatee (bgcalc.wordlist): all the values matching a pattern
in the lexicon order, optionally without non-words and restricted by lists
of included/excluded values. The result is stored in KonText's word list
result cache so paging, sorting and export work the same way as with Manatee.

The calculation is synchronous (there is no KonText worker task involved).
"""

import sys
import uuid
from typing import Any, Dict, List, Tuple

from bgcalc.wordlist import cached

from ..abstract import CalcTask, ListCalcResult, UnsupportedBackendFeature, WordlistService
from .client import MQueryClient
from .corpus import MQueryKCorpus

SUPPORTED_NUMS = ('frq', 'arf', 'docf')


def wordlist_request(corp: MQueryKCorpus, form) -> Dict[str, Any]:
    if '.' in (form.wlattr or ''):
        raise UnsupportedBackendFeature(
            f'Word lists of structural attributes are not supported by the search backend "{corp.backend_id}"')
    if form.wlnums not in SUPPORTED_NUMS:
        raise UnsupportedBackendFeature(
            f'Word list frequency type "{form.wlnums}" is not supported by the search backend "{corp.backend_id}"')
    ans = dict(
        attr=form.wlattr,
        pattern=(form.wlpat or '').strip(),
        sortBy=form.wlnums,
        minFreq=int(form.wlminfreq),
        # (the same interpretation of the argument as in bgcalc.wordlist)
        excludeNonWords=not form.include_nonwords,
        include=list(form.pfilter_words or []),
        exclude=list(form.nfilter_words or []),
        complete=True)
    if corp.mquery_subcorpus:
        ans['subcorpus'] = corp.mquery_subcorpus
    return ans


def wordlist_items(form, items: List[Dict[str, Any]]) -> List[Tuple[str, Any]]:
    """
    Convert MQuery word list items to KonText's (value, freq) pairs
    (ARF is rounded the same way as in bgcalc.wordlist)
    """
    if form.wlnums == 'arf':
        return [(item['value'], round(float(item['freq']), 1)) for item in items]
    return [(item['value'], int(item['freq'])) for item in items]


class MQueryWordlistService(WordlistService):

    def __init__(self, client: MQueryClient):
        self._client = client

    async def _calculate(self, corp: MQueryKCorpus, form):
        @cached
        async def calc(corp: MQueryKCorpus, args, max_items: int):
            ans = await self._client.post('/word-list', corp.corpname, wordlist_request(corp, args))
            return wordlist_items(args, ans.get('items') or [])[:max_items]

        await calc(corp, form, sys.maxsize)

    async def calculate(self, corp, form, user_id):
        await self._calculate(corp, form)
        return ListCalcResult()

    async def submit(self, corp, form):
        await self._calculate(corp, form)
        return CalcTask(ident=f'mquery-wordlist-{uuid.uuid4()}', status='SUCCESS')

    async def aux_data_status(self, corp, attrname):
        return 100.0  # no auxiliary data are prepared by KonText
