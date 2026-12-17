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
Concordances calculated by MQuery.

MQuery is stateless: each request describes the whole concordance by a chain
of operations ("ops") - see MQuery's PLAN-conc-ops.md. KonText's own operation
chain (q = ['aword,[...]', 'p0 0 1 [...]', 's word/i 1<0', ...]) is therefore
translated to MQuery ops and sent with each request. MQuery's concordance cache
makes the replay cheap.

A plain query (a chain with a single operation) can be calculated asynchronously
(see the `async` argument of MQuery's /concordance): the first page is available
once the respective lines are found and the rest of the concordance is calculated
in the background. The client then polls the progress (get_calc_status) and all
the other requests on the same query are served from the partial result or they
wait (on MQuery's side) for the complete concordance.
"""

import logging
import zlib
from typing import Any, Dict, List, Optional, Tuple

from conclib.abstract import AbstractConcordance

from ..abstract import ConcCalcStatus, ConcordanceService, ConcQuery, UnsupportedBackendFeature
from .client import MQueryClient, MQueryError, MQueryQueryError
from .corpus import MQueryKCorpus

SUPPORTED_OPS = frozenset('qapPnNsrfDFxX')

MAX_KWIC_ROWS = 1000
"""MQuery's limit for the number of lines in the kwiclines format"""


class UnsupportedConcOperation(UnsupportedBackendFeature):
    pass


def _op_seed(q: ConcQuery, idx: int) -> int:
    """
    A deterministic seed for shuffling so all the pages of a concordance
    (= repeated replays of the chain) see the same lines.
    """
    return (zlib.crc32('\n'.join(q[:idx + 1]).encode('utf-8')) & 0x7fffffff) or 1


def translate_sort(crit: str) -> List[Dict[str, Any]]:
    """
    Translate KonText's (Manatee's) sort criteria (e.g. 'word/i 1<0', 'lemma/r -1<0 tag 0~0>0')
    to MQuery sort levels
    """
    items = crit.split()
    if not items or len(items) % 2:
        raise UnsupportedConcOperation(f'Unsupported sort criteria: {crit}')
    ans = []
    for i in range(0, len(items), 2):
        attr, _, flags = items[i].partition('/')
        if set(flags) - set('ir'):
            raise UnsupportedConcOperation(f'Unsupported sort flags: {flags}')
        level = dict(attr=attr, ctx=items[i + 1])
        if 'i' in flags:
            level['ignoreCase'] = True
        if 'r' in flags:
            level['retrograde'] = True
        ans.append(level)
    return ans


def translate_filter(code: str, args: str) -> Dict[str, Any]:
    try:
        lctx, rctx, rank, query = args.split(None, 3)
        rank = int(rank)
    except ValueError:
        raise UnsupportedConcOperation(f'Invalid filter arguments: {args}')
    ans = dict(op='filter', positive=code in 'pP', **{'from': lctx, 'to': rctx}, q=query)
    if rank != 1:
        ans['rank'] = rank
    if code in 'PN':
        ans['excludeKwic'] = True
    return ans


def translate_ops(q: ConcQuery, corp: MQueryKCorpus) -> List[Dict[str, Any]]:
    """
    Translate KonText's concordance operation chain to MQuery ops
    """
    if not q:
        raise UnsupportedConcOperation('Empty query')
    first = q[0]
    if first[:1] == 'q':
        ans = [dict(op='query', q=first[1:])]
        default_attr = corp.get_conf('DEFAULTATTR')
        if default_attr:
            ans[0]['defaultAttr'] = default_attr
    elif first[:1] == 'a':
        attr, query = first[1:].split(',', 1)
        ans = [dict(op='query', q=query, defaultAttr=attr)]
    else:
        raise UnsupportedConcOperation(f'Unsupported initial operation: {first[:1]}')
    for i, op in enumerate(q[1:], 1):
        code, args = op[:1], op[1:]
        if code in 'pPnN':
            ans.append(translate_filter(code, args))
        elif code == 's':
            if args.startswith('*'):
                raise UnsupportedConcOperation('GDEX sorting is not supported by the search backend')
            ans.append(dict(op='sort', levels=translate_sort(args)))
        elif code == 'r':
            try:
                ans.append(dict(op='sample', size=int(args)))
            except ValueError:
                raise UnsupportedConcOperation(f'Unsupported sample size: {args}')
        elif code == 'f':
            ans.append(dict(op='shuffle', seed=_op_seed(q, i)))
        elif code == 'D':
            ans.append(dict(op='removeNested'))
        elif code == 'F':
            ans.append(dict(op='firstInStruct', struct=args))
        elif code == 'x' and args[:1] == '-':
            # the aligned corpus becomes the main one (subsequent operations refer to it)
            ans.append(dict(op='switchAligned', corpus=args[1:]))
        elif code == 'x':
            ans.append(dict(op='swapKwicColl', coll=int(args)))
        elif code == 'X':
            # removes lines without an aligned segment in the corpus (an aligned corpus without a query)
            ans.append(dict(op='filterAligned', corpus=args))
        else:
            raise UnsupportedConcOperation(
                f'Concordance operation "{code}" is not supported by the search backend')
    return ans


class MQueryConcordance(AbstractConcordance):
    """
    A concordance calculated by MQuery. It keeps the translated operation chain
    and the size; KWIC lines are fetched on demand.
    """

    def __init__(
            self, corp: MQueryKCorpus, q: ConcQuery, ops: List[Dict[str, Any]], size: int,
            user_id: Optional[int] = None, finished: bool = True):
        self._corp = corp
        self._q = tuple(q)
        self._ops = ops
        self._size = size
        self._user_id = user_id
        self._finished = finished
        self._arf: Optional[float] = None

    @property
    def orig_corp(self) -> MQueryKCorpus:
        return self._corp

    @property
    def corp(self) -> MQueryKCorpus:
        return self._corp

    @property
    def q(self) -> Tuple[str, ...]:
        return self._q

    @property
    def ops(self) -> List[Dict[str, Any]]:
        return self._ops

    @property
    def switches_corpus(self) -> bool:
        """
        True if the chain makes an aligned corpus the main one (`x-` operation).
        """
        return any(op['op'] == 'switchAligned' for op in self._ops)

    @property
    def user_id(self) -> Optional[int]:
        return self._user_id

    def size(self) -> int:
        return self._size

    def fullsize(self) -> int:
        return self._size

    def finished(self) -> bool:
        return self._finished

    def set_arf(self, arf: Optional[float]):
        self._arf = arf

    def compute_ARF(self) -> float:
        return self._arf if self._arf is not None else 0.0

    def get_conc_file(self) -> Optional[str]:
        return None


class MQueryConcordanceService(ConcordanceService):

    def __init__(self, client: MQueryClient):
        self._client = client

    @property
    def client(self) -> MQueryClient:
        return self._client

    @staticmethod
    def request_base(corp: MQueryKCorpus, ops: List[Dict[str, Any]]) -> Dict[str, Any]:
        """
        Arguments describing a concordance (accepted by all the MQuery endpoints building a concordance)
        """
        ans = dict(ops=ops)
        if corp.mquery_subcorpus:
            ans['subcorpus'] = corp.mquery_subcorpus
        return ans

    async def fetch_size(self, corp: MQueryKCorpus, ops: List[Dict[str, Any]]) -> int:
        ans = await self._client.post(
            '/concordance', corp.corpname,
            dict(self.request_base(corp, ops), format='kwiclines', maxRows=1, attrs=corp.get_conf('DEFAULTATTR') or 'word'))
        return int(ans.get('concSize', 0))

    async def fetch_size_async(
            self, corp: MQueryKCorpus, ops: List[Dict[str, Any]], min_size: int) -> Tuple[int, bool]:
        """
        Start (or join) an asynchronous calculation of a concordance and wait until
        at least min_size lines are available (or the calculation finishes).
        Returns the current size and whether the calculation has finished.
        """
        args = dict(
            self.request_base(corp, ops), format='kwiclines', rowsOffset=max(0, min_size - 1), maxRows=1,
            attrs=corp.get_conf('DEFAULTATTR') or 'word')
        args['async'] = 1
        try:
            ans = await self._client.post('/concordance', corp.corpname, args)
        except MQueryQueryError as ex:
            if not args['rowsOffset'] or ex.op_index is not None:
                raise
            # the (finished) concordance is smaller than min_size
            args['rowsOffset'] = 0
            ans = await self._client.post('/concordance', corp.corpname, args)
        return int(ans.get('concSize', 0)), bool(ans.get('finished', True))

    async def fetch_calc_status(self, corp: MQueryKCorpus, ops: List[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
        """
        Get a progress of an asynchronous calculation (None if there is no such calculation)
        """
        try:
            return await self._client.post('/conc-calc-status', corp.corpname, self.request_base(corp, ops))
        except MQueryError as ex:
            if ex.status == 404:
                return None
            raise

    async def fetch_size_and_arf(self, corp: MQueryKCorpus, ops: List[Dict[str, Any]]) -> Tuple[int, float]:
        """
        Concordance size and its average reduced frequency (ARF)
        """
        ans = await self._client.post('/term-frequency', corp.corpname, self.request_base(corp, ops))
        return int(ans.get('total', 0)), float(ans.get('arf') or 0)

    async def fetch_arf(self, conc: MQueryConcordance) -> Optional[float]:
        _, arf = await self.fetch_size_and_arf(conc.corp, conc.ops)
        return arf

    async def fetch_kwic_page(
            self, conc: MQueryConcordance, fromline: int, toline: int,
            kwic_view: Dict[str, Any]) -> List[Dict[str, Any]]:
        """
        Fetch KWIC lines [fromline, toline) of a concordance in Manatee's KWICLines
        format. The kwic_view argument has the same form as in the FQS backend
        (left, right, attrs, ctxattrs, structs, refs).
        """
        lines, _ = await self.fetch_kwic_page_ext(conc, fromline, toline, kwic_view)
        return lines

    async def fetch_kwic_page_ext(
            self, conc: MQueryConcordance, fromline: int, toline: int,
            kwic_view: Dict[str, Any], aligned_corpus: Optional[str] = None) -> Tuple[List[Dict[str, Any]], List[str]]:
        """
        Like fetch_kwic_page but optionally for an aligned corpus (in such case, the lines
        are the aligned ones - see Manatee's Concordance.switch_aligned). Returns also names
        of aligned corpora which are part of the concordance (e.g. via `within corp2: [...]`).
        """
        toline = min(toline, conc.size())
        ans = []
        in_conc: List[str] = []
        while fromline < toline:
            num = min(toline - fromline, MAX_KWIC_ROWS)
            args = dict(
                self.request_base(conc.corp, conc.ops), format='kwiclines', rowsOffset=fromline, maxRows=num,
                leftCtx=kwic_view['left'], rightCtx=kwic_view['right'], attrs=kwic_view['attrs'],
                ctxAttrs=kwic_view['ctxattrs'], structs=kwic_view['structs'],
                refs=kwic_view['refs'])
            if aligned_corpus:
                args['alignedCorpus'] = aligned_corpus
            if not conc.finished():
                # lines are read from the partial result of the running calculation
                args['async'] = 1
            resp = await self._client.post('/concordance', conc.corp.corpname, args)
            lines = resp.get('lines') or []
            in_conc = resp.get('alignedCorpora') or []
            ans.extend(lines)
            if len(lines) < num:
                break
            fromline += num
        return ans, in_conc

    async def get_conc(
            self, corp, user_id, q=None, fromp=0, pagesize=0, asnc=0, handle_as_slow_query=False, cutoff=0):
        if cutoff:
            raise UnsupportedConcOperation('Concordance size limit (cutoff) is not supported by the search backend')
        ops = translate_ops(q, corp)
        if asnc and len(ops) == 1:
            # (any other operation requires a complete concordance)
            size, finished = await self.fetch_size_async(corp, ops, max(1, fromp) * pagesize)
            return MQueryConcordance(corp, q, ops, size, user_id, finished=finished)
        size = await self.fetch_size(corp, ops)
        return MQueryConcordance(corp, q, ops, size, user_id)

    async def require_existing_conc(self, corp, q, cutoff):
        # note: in case the base query is being calculated asynchronously, MQuery waits
        # for the calculation and uses its result (no recalculation)
        return await self.get_conc(corp, None, q, asnc=0, cutoff=cutoff)

    async def get_calc_status(self, corp, q, cutoff):
        ops = translate_ops(q, corp)
        if len(ops) == 1:
            status = await self.fetch_calc_status(corp, ops)
            if status is not None and status.get('error'):
                raise MQueryError(f'MQuery error: {status["error"]}')
            if status is not None and not status.get('finished', True):
                size = int(status.get('concSize', 0))
                return ConcCalcStatus(
                    finished=False,
                    concsize=size,
                    fullsize=int(status.get('fullSize', size)),
                    relconcsize=1000000.0 * size / corp.search_size if corp.search_size else 0,
                    arf=None)
        # finished (or synchronous) calculation => the concordance is cached
        arf = None
        if corp.subcorpus_id:  # (KonText does not show ARF for subcorpora)
            size = await self.fetch_size(corp, ops)
        else:
            size, arf = await self.fetch_size_and_arf(corp, ops)
        return ConcCalcStatus(
            finished=True,
            concsize=size,
            fullsize=size,
            relconcsize=1000000.0 * size / corp.search_size if corp.search_size else 0,
            arf=round(arf, 2) if arf is not None else None)

    async def get_stored_size(self, corp, q, cutoff):
        # note: this is called when rendering a result page, i.e. it must not wait for a running
        # asynchronous calculation (MQuery holds any non-async request until the calculation finishes)
        try:
            ops = translate_ops(q, corp)
            status = await self.fetch_calc_status(corp, ops[:1])
            if status is not None:
                if status.get('error'):
                    return None, None
                if len(ops) == 1:
                    size = int(status.get('concSize', 0))
                    return size, int(status.get('fullSize', size))
                if not status.get('finished', True):
                    return None, None
            size = await self.fetch_size(corp, ops)
        except (UnsupportedBackendFeature, MQueryError) as ex:
            logging.getLogger(__name__).warning(f'Failed to get size of concordance {q}: {ex}')
            return None, None
        return size, size

    def kwic(self, corp, conc, all_corp_merged_posattrs):
        from .kwic import MQueryKwic
        return MQueryKwic(corp, conc, all_corp_merged_posattrs, self)
