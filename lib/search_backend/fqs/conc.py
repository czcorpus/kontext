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
Concordances served by Pando.

A KonText concordance is described by its chain of operations (q), e.g.
('aword,[lemma="jury"]', 'p-1 -1 1 [tag="AT.*"]', 'sword/i -1<0'). Pando
keeps no durable concordance, so each request replays the chain as a Pando
program (Pando caches query results and sort indexes, so a replay is cheap):

    A = [lemma="jury"]; F1 = [tag="AT.*"]; filter A by F1 on match[-1]..match[-1];
    sort A by form %c on match[-1]..match[-1]; cat A 0 19

Queries are read in the corpus's query language (Pando's own "pando-cql" by default,
see FqsKCorpus.query_language). A query may also name its language as its first word
(e.g. 'MANATEE [lemma="dog"]'), Pando handles that itself.
"""

import logging
import re
import zlib
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

from conclib.abstract import AbstractConcordance

from ..abstract import QUERY_LANG_PANDO, ConcCalcStatus, ConcordanceService, ConcQuery, UnsupportedBackendFeature
from .client import PandoClient, PandoError
from .corpus import FqsKCorpus, posattr_to_pando

HITS_SET = 'A'

# concordance operations (the first character of a "q" item) the backend can replay
SUPPORTED_OPS = frozenset('qapPnNrfs')


class UnsupportedConcOperation(UnsupportedBackendFeature):
    pass


@dataclass
class PandoRecipe:
    """
    A Pando representation of KonText's concordance operations chain
    """
    query: str
    default_attr: Optional[str] = None
    dialect: str = QUERY_LANG_PANDO
    """Pando's query language the query and the filter queries are read in"""
    commands: List[str] = field(default_factory=list)
    """program commands applied to the hit set (filter, sort, sample, shuffle)"""

    subcorpus: Optional[Dict[str, Any]] = None
    """Pando's per-request subcorpus definition (see FqsKSubcorpus)"""

    @property
    def is_plain_query(self) -> bool:
        """
        True if the concordance can be obtained via the /query API (which provides
        asynchronous totals). FQS's /query accepts only subcorpora stored in FQS
        so for a subcorpus, /run is always used.
        """
        return len(self.commands) == 0 and self.subcorpus is None

    def program(self, *tail: str) -> str:
        return '; '.join([f'{HITS_SET} = {self.query}'] + self.commands + list(tail))

    def request_base(self) -> Dict[str, Any]:
        ans = {'dialect': self.dialect}
        if self.default_attr:
            ans['default_attr'] = self.default_attr
        if self.subcorpus:
            ans['subcorpus'] = self.subcorpus
        return ans


def _op_seed(q: ConcQuery, idx: int) -> int:
    """
    A deterministic seed for a random operation (sample, shuffle) so all the pages
    of a concordance (= repeated replays of the chain) see the same lines.
    """
    return (zlib.crc32('\n'.join(q[:idx + 1]).encode('utf-8')) & 0x7fffffff) or 1


def program_attr(attr: str, corp: FqsKCorpus) -> str:
    """
    Translate a KonText attribute name into a name used in Pando program commands
    (positional: word => form; structural: doc.id => doc_id)
    """
    if '.' in attr:
        return attr.replace('.', '_')
    return posattr_to_pando(attr, corp.pando_info.pando_posattrs)


_CTX_ITEM = re.compile(r'^(-?\d+)(?:([<>])(\d+))?$')


def _ctx_anchor(ctx_item: str) -> str:
    """
    Manatee context position (e.g. -1<0, 3>0; a bare number N means N<0)
    => Pando anchor (match[-1], matchend[3])
    """
    srch = _CTX_ITEM.match(ctx_item)
    if not srch:
        raise UnsupportedConcOperation(f'Unsupported context specification: {ctx_item}')
    offset, side, coll = int(srch.group(1)), srch.group(2) or '<', srch.group(3) or '0'
    if coll != '0':
        raise UnsupportedConcOperation('Positions relative to a filter collocation are not supported')
    base = 'match' if side == '<' else 'matchend'
    return f'{base}[{offset}]' if offset else base


def ctx_range(ctx: str) -> Tuple[str, str]:
    """
    Manatee context (e.g. -1<0, 0~0>0) => Pando range anchors (from, to)
    """
    items = ctx.split('~')
    if len(items) > 2:
        raise UnsupportedConcOperation(f'Unsupported context specification: {ctx}')
    return _ctx_anchor(items[0]), _ctx_anchor(items[-1])



def translate_sort(crit: str, corp: FqsKCorpus) -> str:
    """
    Manatee sort criterion (e.g. 'word/i -1<0~-3<0') => Pando sort command
    """
    items = crit.split()
    if len(items) == 0 or len(items) > 2:
        raise UnsupportedConcOperation('Multi-level sorting is not supported by the search backend')
    attr, _, flags = items[0].partition('/')
    if attr.startswith('-'):
        raise UnsupportedConcOperation('Reversed sorting is not supported by the search backend')
    pflags = ''
    if 'i' in flags:
        pflags += 'c'
    if 'r' in flags:
        pflags += 'r'
    cmd = f'sort {HITS_SET} by {program_attr(attr, corp)}' + (f' %{pflags}' if pflags else '')
    if len(items) == 2:
        beg, end = ctx_range(items[1])
        cmd += f' on {beg}..{end}'
    return cmd


_FILTER_OP = re.compile(r'^([nNpP])(-?\d+)(:\w+)?\s+(-?\d+)(:\w+)?\s+(-?\d+)\s+(.+)$', re.DOTALL)


def _filter_anchor(pos: int, is_left: bool) -> str:
    # Manatee: negative positions are relative to the KWIC start, positive ones to the
    # KWIC end; zero means the KWIC start for the left edge and the KWIC end for the right one
    if pos < 0 or (pos == 0 and is_left):
        return f'match[{pos}]' if pos else 'match'
    return f'matchend[{pos}]' if pos else 'matchend'


def translate_filter(op: str, name: str) -> Tuple[str, str]:
    """
    Manatee filter (e.g. 'p-5 5 1 [tag="A.*"]') => (Pando query assignment, filter command)
    """
    srch = _FILTER_OP.match(op)
    if not srch:
        raise UnsupportedConcOperation(f'Unsupported filter: {op}')
    code, lpos, lunit, rpos, runit, rank, query = srch.groups()
    if lunit or runit:
        raise UnsupportedConcOperation('Filter context given in structures is not supported by the search backend')
    neg = ' not' if code in 'nN' else ''
    window = f'{_filter_anchor(int(lpos), True)}..{_filter_anchor(int(rpos), False)}'
    cmd = f'filter {HITS_SET}{neg} by {name} on {window}'
    if int(rank) not in (0, 1):
        cmd += f' rank {rank}'
    if code in 'PN':
        cmd += ' excluding match'
    return f'{name} = {query.strip()}', cmd


def translate_ops(q: ConcQuery, corp: FqsKCorpus) -> PandoRecipe:
    if not q:
        raise UnsupportedConcOperation('Empty query')
    first = q[0]
    if first[:1] == 'q':
        recipe = PandoRecipe(query=first[1:], dialect=corp.query_language)
    elif first[:1] == 'a':
        attr, query = first[1:].split(',', 1)
        recipe = PandoRecipe(query=query, default_attr=attr, dialect=corp.query_language)
    else:
        raise UnsupportedConcOperation(f'Unsupported initial operation: {first[:1]}')
    num_filters = 0
    for i, op in enumerate(q[1:], 1):
        code, args = op[:1], op[1:]
        if code in 'pPnN':
            num_filters += 1
            assignment, cmd = translate_filter(op, f'F{num_filters}')
            recipe.commands += [assignment, cmd]
        elif code == 's':
            recipe.commands.append(translate_sort(args, corp))
        elif code == 'r':
            recipe.commands.append(f'sample {HITS_SET} {int(args)} seed {_op_seed(q, i)}')
        elif code == 'f':
            recipe.commands.append(f'shuffle {HITS_SET} seed {_op_seed(q, i)}')
        else:
            raise UnsupportedConcOperation(f'Concordance operation "{code}" is not supported by the search backend')
    recipe.subcorpus = corp.pando_subcorpus
    return recipe


class FqsConcordance(AbstractConcordance):
    """
    A concordance calculated by Pando. It keeps the recipe and the latest
    known size; KWIC lines are fetched by FqsKwic.
    """

    def __init__(
            self, corp: FqsKCorpus, q: ConcQuery, recipe: PandoRecipe, size: int, finished: bool,
            user_id: Optional[int] = None):
        self._corp = corp
        self._q = tuple(q)
        self._recipe = recipe
        self._size = size
        self._finished = finished
        self._user_id = user_id
        self._arf: Optional[float] = None

    @property
    def orig_corp(self) -> FqsKCorpus:
        return self._corp

    @property
    def corp(self) -> FqsKCorpus:
        return self._corp

    @property
    def q(self) -> Tuple[str, ...]:
        return self._q

    @property
    def recipe(self) -> PandoRecipe:
        return self._recipe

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


class FqsConcordanceService(ConcordanceService):

    def __init__(self, client: PandoClient):
        self._client = client

    @property
    def client(self) -> PandoClient:
        return self._client

    async def fetch_size(
            self, corp: FqsKCorpus, recipe: PandoRecipe, asnc: bool,
            user_id: Optional[int] = None) -> Tuple[int, bool]:
        """
        Get a size of a concordance. For a plain query, the size may be
        calculated in background (asnc=True) - in such case, the returned size
        is just the number of hits found so far.

        returns: (size, finished)
        """
        if recipe.is_plain_query:
            ans = await self._client.post(
                corp.corpname, '/query',
                dict(recipe.request_base(), query=recipe.query, limit=0, total='async' if asnc else True),
                user_id=user_id)
            job = ans.get('job') or {}
            if job:
                return int(job.get('total', job.get('counted', 0)) or 0), bool(job.get('finished'))
            page = ans.get('page', {})
            return int(page.get('total', 0)), bool(page.get('total_exact', True))
        ans = await self._client.post(
            corp.corpname, '/run', dict(recipe.request_base(), cql=recipe.program(f'size {HITS_SET}')),
            user_id=user_id)
        return int(ans if not isinstance(ans, dict) else ans.get('size', ans.get('total', 0))), True

    async def fetch_arf(self, conc: FqsConcordance) -> Optional[float]:
        ans = await self._client.post(
            conc.corp.corpname, '/run',
            dict(conc.recipe.request_base(), cql=conc.recipe.program(f'arf {HITS_SET}')), user_id=conc.user_id)
        if isinstance(ans, (int, float)):
            return float(ans)
        if isinstance(ans, dict) and isinstance(ans.get('arf'), (int, float)):
            return float(ans['arf'])
        return None

    async def fetch_kwic_page(
            self, conc: FqsConcordance, fromline: int, toline: int, kwic_view: Dict[str, Any]) -> List[Dict[str, Any]]:
        """
        Fetch KWIC lines [fromline, toline) of a concordance in Manatee's KWICLines
        format (see Pando's "kwic_view").
        """
        if toline <= fromline:
            return []
        recipe = conc.recipe
        if recipe.is_plain_query:
            ans = await self._client.post(
                conc.corp.corpname, '/query',
                dict(recipe.request_base(), query=recipe.query, offset=fromline, limit=toline - fromline,
                     total=False, kwic_view=kwic_view),
                user_id=conc.user_id)
        else:
            ans = await self._client.post(
                conc.corp.corpname, '/run',
                dict(recipe.request_base(), cql=recipe.program(f'cat {HITS_SET} {fromline} {toline - 1}'),
                     kwic_view=kwic_view),
                user_id=conc.user_id)
        return [h['kwic_view'] for h in ans.get('hits', []) if h.get('kwic_view')]

    async def get_conc(
            self, corp, user_id, q=None, fromp=0, pagesize=0, asnc=0, handle_as_slow_query=False, cutoff=0):
        if cutoff:
            raise UnsupportedConcOperation('Concordance size limit (cutoff) is not supported by the search backend')
        recipe = translate_ops(q, corp)
        size, finished = await self.fetch_size(corp, recipe, bool(asnc), user_id)
        return FqsConcordance(corp, q, recipe, size, finished, user_id)

    async def require_existing_conc(self, corp, q, cutoff):
        return await self.get_conc(corp, None, q, asnc=0, cutoff=cutoff)

    async def get_calc_status(self, corp, q, cutoff):
        recipe = translate_ops(q, corp)
        size, finished = await self.fetch_size(corp, recipe, True)
        return ConcCalcStatus(
            finished=finished,
            concsize=size,
            fullsize=size,
            relconcsize=1000000.0 * size / corp.search_size if corp.search_size else 0,
            arf=None)

    async def get_stored_size(self, corp, q, cutoff):
        # Pando does not keep concordances but it caches results so asking again is cheap
        try:
            recipe = translate_ops(q, corp)
            size, _ = await self.fetch_size(corp, recipe, True)
        except (UnsupportedBackendFeature, PandoError) as ex:
            logging.getLogger(__name__).warning(f'Failed to get size of concordance {q}: {ex}')
            return None, None
        return size, size

    def kwic(self, corp, conc, all_corp_merged_posattrs):
        from .kwic import FqsKwic
        return FqsKwic(corp, conc, all_corp_merged_posattrs, self)
