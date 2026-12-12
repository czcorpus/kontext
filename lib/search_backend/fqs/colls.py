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
Collocations calculated by Pando.

Pando provides collocates of a concordance within a window (`coll A by attr`)
with their co-occurrence counts and corpus frequencies. Association measures are
computed here, using the same formulas and inputs as Manatee (Pando's own scores
use the number of window positions instead of the number of hits as the node
frequency, so they differ from Manatee's).
"""

import logging
import math
import pickle
from typing import Any, Awaitable, Callable, Dict, List

import aiofiles
from bgcalc.coll_calc import CalculateCollsResult, CollCalcArgs, CollCalcCache
from strings import escape_attr_val

from ..abstract import CollService, UnsupportedBackendFeature
from .client import PandoClient
from .conc import HITS_SET, program_attr, translate_ops
from .corpus import FqsKCorpus

MAX_COLLOCATES = 10_000_000

GetCorpusFn = Callable[..., Awaitable[FqsKCorpus]]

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


def _xlx(x: float) -> float:
    return 0.0 if x <= 0.0 else x * math.log(x)


def _mi(f_ab, f_a, f_b, n):
    return math.log(f_ab * n / (f_a * f_b)) / math.log(2.0)


# Manatee's bigram functions (corp/bgrstat.cc): f_ab = co-occurrences,
# f_a = collocate's corpus frequency, f_b = number of concordance hits, n = corpus size
MEASURES: Dict[str, Callable[[float, float, float, float], float]] = {
    't': lambda f_ab, f_a, f_b, n: (f_ab - f_a * f_b / n) / math.sqrt(f_ab),
    'm': _mi,
    '3': lambda f_ab, f_a, f_b, n: math.log(f_ab ** 3 * n / (f_a * f_b)) / math.log(2.0),
    'l': lambda f_ab, f_a, f_b, n: 2 * (
        _xlx(f_ab) + _xlx(f_a - f_ab) + _xlx(f_b - f_ab) + _xlx(n) + _xlx(n + f_ab - f_a - f_b)
        - _xlx(f_a) - _xlx(f_b) - _xlx(n - f_a) - _xlx(n - f_b)),
    's': lambda f_ab, f_a, f_b, n: min(f_ab / f_b, f_ab / f_a),
    'p': lambda f_ab, f_a, f_b, n: _mi(f_ab, f_a, f_b, n) * math.log(f_ab + 1),
    'r': lambda f_ab, f_a, f_b, n: f_ab / f_a * 100.0,
    'f': lambda f_ab, f_a, f_b, n: f_ab,
    'd': lambda f_ab, f_a, f_b, n: 14.0 + math.log(2.0 * f_ab / (f_a + f_b)) / math.log(2.0),
}

SUPPORTED_MEASURES = ''.join(MEASURES.keys())


def coll_window(cfromw: int, ctow: int) -> (int, int):
    """
    Manatee's collocation window (positions relative to the KWIC, the KWIC itself excluded)
    => Pando's (left, right) window sizes
    """
    if cfromw > ctow:
        raise UnsupportedBackendFeature('Invalid collocation window')
    if cfromw > 1 or ctow < -1:
        raise UnsupportedBackendFeature(
            'The search backend supports only collocation windows adjacent to the KWIC')
    return max(0, -cfromw), max(0, ctow)


class FqsCollService(CollService):

    def __init__(self, client: PandoClient, get_corpus: GetCorpusFn):
        self._client = client
        self._get_corpus = get_corpus

    async def _collocs(self, args: CollCalcArgs, corp: FqsKCorpus) -> Dict[str, Any]:
        """
        An equivalent of PyConc.collocs
        """
        if '.' in args.cattr:
            raise UnsupportedBackendFeature('Collocations of structural attributes are not supported')
        for m in (args.csortfn + args.cbgrfns):
            if m not in MEASURES:
                raise UnsupportedBackendFeature(f'Collocation measure "{m}" is not supported by the search backend')
        left, right = coll_window(args.cfromw, args.ctow)
        recipe = translate_ops(args.q, corp)
        program = recipe.program(
            f'set left {left}', f'set right {right}', f'set min-freq {max(1, args.cminbgr)}',
            'set coll-count hits', f'set max-items {MAX_COLLOCATES}', 'set measures logdice',
            f'coll {HITS_SET} by {program_attr(args.cattr, corp)}')
        ans = await self._client.post(
            corp.corpname, '/run', dict(recipe.request_base(), cql=program, limit=MAX_COLLOCATES),
            user_id=args.user_id)
        f_b = float(ans.get('matches', 0))  # number of hits
        # Within a subcorpus, f_a is the collocate's frequency in the subcorpus but (just like
        # in Manatee) the size of the whole corpus is used as N
        n = float(corp.pando_info.size)
        sort_fn = MEASURES[args.csortfn]
        qfilter = '%s{} {} 1 [{}="%s"]'.format(args.cfromw, args.ctow, args.cattr)
        rows = []
        for c in ans.get('collocates', []):
            f_ab, f_a = float(c['obs']), float(c['freq'])
            if f_a < args.cminfreq or f_ab < args.cminbgr or f_ab <= 0 or f_a <= 0 or f_b <= 0:
                continue
            rows.append((sort_fn(f_ab, f_a, f_b, n), c['word'], f_ab, f_a))
        rows.sort(key=lambda x: x[0], reverse=True)
        items = []
        for _, word, f_ab, f_a in rows:
            items.append(dict(
                str=word,
                freq=int(f_ab),
                Stats=[{'s': '%.3f' % MEASURES[s](f_ab, f_a, f_b, n)} for s in args.cbgrfns],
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
