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
Collocations calculated by MQuery (/collocations).

MQuery calculates collocations by Manatee's CollocItems with a single measure
per request. KonText typically shows several measures, so one request per
measure is sent and the results are joined by collocates. Just like the legacy
backend (see bgcalc.coll_calc), the number of items is limited by the
concordance size (Manatee's top-N selection orders ties differently for
different N).
"""

import asyncio
import logging
import pickle
from typing import Any, Awaitable, Callable, Dict

import aiofiles
from bgcalc.coll_calc import CalculateCollsResult, CollCalcArgs, CollCalcCache
from strings import escape_attr_val

from ..abstract import CollService, UnsupportedBackendFeature
from .client import MQueryClient
from .conc import MQueryConcordanceService, translate_ops
from .corpus import MQueryKCorpus

GetCorpusFn = Callable[..., Awaitable[MQueryKCorpus]]

STAT_DESC = {
    't': 'T-score',
    'm': 'MI',
    '3': 'MI3',
    'l': 'log likelihood',
    's': 'min. sensitivity',
    'p': 'MI.log_f',
    'r': 'relative freq. [%]',
    'f': 'absolute freq.',
    'd': 'logDice',
}

MEASURES = {
    't': 'tScore',
    'm': 'mutualInfo',
    '3': 'mutualInfo3',
    'l': 'logLikelihood',
    's': 'minSensitivity',
    'p': 'mutualInfoLogF',
    'r': 'relFreq',
    'f': 'absFreq',
    'd': 'logDice',
}

SUPPORTED_MEASURES = ''.join(MEASURES.keys())


def coll_window(cfromw: int, ctow: int) -> Dict[str, Any]:
    """
    Manatee's collocation window (positions relative to the KWIC) => MQuery's arguments
    (srchRangeType, srchLeft, srchRight). MQuery supports windows around the KWIC
    and windows adjacent to the KWIC from the left or from the right.
    """
    if cfromw > ctow:
        raise UnsupportedBackendFeature('Invalid collocation window')
    if cfromw <= 0 <= ctow and (cfromw, ctow) != (0, 0):
        return dict(srchRangeType='both', srchLeft=-cfromw, srchRight=ctow)
    if ctow == -1:
        return dict(srchRangeType='left', srchLeft=-cfromw)
    if cfromw == 1:
        return dict(srchRangeType='right', srchRight=ctow)
    raise UnsupportedBackendFeature(
        'The search backend supports only collocation windows around or adjacent to the KWIC')


class MQueryCollService(CollService):

    def __init__(self, client: MQueryClient, conc_service: MQueryConcordanceService, get_corpus: GetCorpusFn):
        self._client = client
        self._conc_service = conc_service
        self._get_corpus = get_corpus

    async def _collocs(self, args: CollCalcArgs, corp: MQueryKCorpus) -> Dict[str, Any]:
        """
        An equivalent of PyConc.collocs
        """
        if '.' in args.cattr:
            raise UnsupportedBackendFeature('Collocations of structural attributes are not supported')
        for m in (args.csortfn + args.cbgrfns):
            if m not in MEASURES:
                raise UnsupportedBackendFeature(f'Collocation measure "{m}" is not supported by the search backend')
        window = coll_window(args.cfromw, args.ctow)
        ops = translate_ops(args.q, corp)
        conc_size = await self._conc_service.fetch_size(corp, ops)
        if conc_size == 0:
            items = []
        else:
            base = dict(
                MQueryConcordanceService.request_base(corp, ops), srchAttr=args.cattr, **window,
                minCollFreq=args.cminbgr, minCorpFreq=args.cminfreq, maxItems=conc_size + 1)
            measures = [args.csortfn] + [m for m in args.cbgrfns if m != args.csortfn]
            answers = await asyncio.gather(*[
                self._client.post('/collocations', corp.corpname, dict(base, measure=MEASURES[m]))
                for m in measures])
            scores = {
                m: {c['word']: c['score'] for c in ans.get('colls') or []} for m, ans in zip(measures, answers)}
            qfilter = '%s{} {} 1 [{}="%s"]'.format(args.cfromw, args.ctow, args.cattr)
            items = []
            # the first answer is sorted by the requested sorting measure
            for c in answers[0].get('colls') or []:
                word = c['word']
                items.append(dict(
                    str=word,
                    freq=int(c['freq']),
                    Stats=[{'s': '%.3f' % scores[s].get(word, 0.0)} for s in args.cbgrfns],
                    pfilter={'q2': qfilter % ('P', escape_attr_val(word))},
                    nfilter={'q2': qfilter % ('N', escape_attr_val(word))}))
        head = [{'n': ''}, {'n': 'Freq', 's': 'f'}] + [{'n': STAT_DESC.get(s, s), 's': s} for s in args.cbgrfns]
        return dict(Head=head, Items=items)

    async def calculate(self, args: CollCalcArgs) -> CalculateCollsResult:
        if args.cutoff:
            raise UnsupportedBackendFeature('Concordance size limit (cutoff) is not supported by the search backend')
        collstart = (args.collpage - 1) * args.citemsperpage
        collend = collstart + args.citemsperpage
        cache = CollCalcCache(
            corpname=args.corpname, subcname=args.subcorpus_id, subcpath=args.subcorpora_dir,
            user_id=args.user_id, q=args.q, cutoff=args.cutoff)
        collocs, cache_path = await cache.get(
            cattr=args.cattr, csortfn=args.csortfn, cbgrfns=args.cbgrfns, cfromw=args.cfromw, ctow=args.ctow,
            cminbgr=args.cminbgr, cminfreq=args.cminfreq)
        if collocs is None:
            corp = await self._get_corpus(args.corpname, subcorpus=args.subcorpus_id)
            collocs = await self._collocs(args, corp)
            if len(collocs['Items']) > 0:
                try:
                    async with aiofiles.open(cache_path, 'wb') as fw:
                        await fw.write(pickle.dumps(collocs))
                except OSError as ex:
                    logging.getLogger(__name__).warning(f'Failed to cache collocations: {ex}')
        return CalculateCollsResult(
            Head=collocs['Head'],
            attrname=args.cattr,
            processing=0,
            lastpage=not collstart + args.citemsperpage < len(collocs['Items']),
            Items=collocs['Items'][collstart:collend])
