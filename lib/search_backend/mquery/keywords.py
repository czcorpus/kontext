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
Keywords of corpora served by MQuery.

MQuery's /keywords calculates keywords the same way as KonText does with
CNC Manatee (bgcalc.keywords): candidates are the word list items matching
a pattern, they are scored by the simple maths score (and with CNC Manatee
also by logL, chi2 and DIN, including sorting by them and filtering by a score
range). The result is stored in KonText's keywords result cache so paging,
sorting and export work the same way as with Manatee.

The calculation is synchronous (there is no KonText worker task involved).
"""
import math
import uuid
from typing import Any, Dict, List, Optional

from bgcalc.keywords import CNC_SCORE_TYPES, CNCKeywordLine, KeywordLine, cached
from corplib import manatee_is_custom_cnc

from ..abstract import CalcTask, KeywordsService, ListCalcResult, UnsupportedBackendFeature
from .client import MQueryClient
from .corpus import MQueryKCorpus


def _opt_float(v) -> Optional[float]:
    if v is None or v == '':
        return None
    return float(v)


def keywords_request(
        corp: MQueryKCorpus, ref_corp: MQueryKCorpus, form, max_items: int, cnc_scores: bool) -> Dict[str, Any]:
    """
    Create an MQuery /keywords request equivalent to bgcalc.keywords.keywords
    (with CNC Manatee, the score type and filtering by a score range are supported)
    """
    if '.' in (form.wlattr or ''):
        raise UnsupportedBackendFeature(
            f'Keywords of structural attributes are not supported by the search backend "{corp.backend_id}"')
    if form.wlnums != 'frq':
        raise UnsupportedBackendFeature(
            f'Keywords frequency type "{form.wlnums}" is not supported by the search backend "{corp.backend_id}"')
    ans = dict(
        refCorpus=ref_corp.corpname,
        attr=form.wlattr,
        pattern=(form.wlpat or '').strip(),
        minFreq=int(form.wlminfreq),
        maxFreq=int(form.wlmaxfreq or 0),
        # (the same interpretation of the argument as in bgcalc.keywords)
        excludeNonWords=not form.include_nonwords,
        maxItems=max_items)
    if corp.mquery_subcorpus:
        ans['subcorpus'] = corp.mquery_subcorpus
    if ref_corp.mquery_subcorpus:
        ans['refSubcorpus'] = ref_corp.mquery_subcorpus
    if cnc_scores:
        if form.score_type in CNC_SCORE_TYPES:
            ans['scoreType'] = form.score_type
        if form.filter_type and form.filter_type in CNC_SCORE_TYPES:
            ans['filterType'] = form.filter_type
            ans['filterMin'] = _opt_float(form.filter_min_value)
            ans['filterMax'] = _opt_float(form.filter_max_value)
    return ans


def _rounded(v: Optional[float], ndigits: int) -> Optional[float]:
    return None if v is None or math.isnan(v) else round(v, ndigits)


def keywords_lines(items: List[Dict[str, Any]], cnc_scores: bool) -> List[KeywordLine]:
    """
    Convert MQuery keywords to KonText's keyword lines (the same way as bgcalc.keywords)
    """
    ans = []
    for item in items:
        s = item['value']
        cql = f'[term("{s}")]'
        s = s.replace('_', ' ')  # XXX remove in data (see bgcalc.keywords)
        if s.endswith('-x'):
            s = s[:-2]
        common = dict(
            item=s,
            score=_rounded(item.get('score'), 3),
            frq1=int(item['freq1']),
            frq2=int(item['freq2']),
            rel_frq1=_rounded(item.get('relFreq1'), 5),
            rel_frq2=_rounded(item.get('relFreq2'), 5),
            query=cql)
        if cnc_scores:
            ans.append(CNCKeywordLine(
                logL=_rounded(item.get('logL'), 3),
                chi2=_rounded(item.get('chi2'), 3),
                din=_rounded(item.get('din'), 5),
                **common))
        else:
            ans.append(KeywordLine(**common))
    return ans


class MQueryKeywordsService(KeywordsService):

    def __init__(self, client: MQueryClient, get_corpus):
        self._client = client
        self._get_corpus = get_corpus

    async def _calculate(self, corp: MQueryKCorpus, form, max_items: int):
        ref_corp = await self._get_corpus(form.ref_corpname, subcorpus=form.ref_usesubcorp)
        cnc_scores = manatee_is_custom_cnc()

        @cached
        async def calc(corp: MQueryKCorpus, ref_corp: MQueryKCorpus, args, max_items: int):
            ans = await self._client.post(
                '/keywords', corp.corpname, keywords_request(corp, ref_corp, args, max_items, cnc_scores))
            return keywords_lines(ans.get('items') or [], cnc_scores)

        await calc(corp, ref_corp, form, max_items)

    async def calculate(self, corp, form, user_id, max_items):
        await self._calculate(corp, form, max_items)
        return ListCalcResult()

    async def submit(self, corp, form, max_items):
        await self._calculate(corp, form, max_items)
        return CalcTask(ident=f'mquery-keywords-{uuid.uuid4()}', status='SUCCESS')
