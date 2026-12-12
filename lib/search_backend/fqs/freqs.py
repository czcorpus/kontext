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
Frequency distributions calculated by Pando.

KonText's frequency criteria (Manatee notation, e.g. 'lemma/i 0~0>0 tag 1>0')
are translated into Pando's `freq A by lemma %c on match..matchend, tag on matchend[1]..matchend[1]`.
Pando returns a whole distribution which is stored (and paginated) the same way
as Manatee's results (see bgcalc.freqs.storage).
"""

import logging
from dataclasses import dataclass
from typing import Any, Awaitable, Callable, Dict, List, Optional

import l10n
from action.errors import UserReadableException
from bgcalc.errors import CalcArgsAssertionError
from bgcalc.freqs import filter_ct_dist, format_freqs_page
from bgcalc.freqs.storage import find_cached_result, stored_to_fs
from bgcalc.freqs.types import FreqCalcArgs, FreqCalcResult
from conclib.freq import FreqData, FreqItem

from ..abstract import FreqService, UnsupportedBackendFeature
from .client import PandoClient
from .conc import HITS_SET, PandoRecipe, ctx_range, program_attr, translate_ops
from .corpus import FqsKCorpus
from .texttypes import FqsStructNormsCalc, show_values

MAX_ZERO_FREQ_VALUES = 100_000

GetCorpusFn = Callable[[str], Awaitable[FqsKCorpus]]


@dataclass
class FreqField:
    attr: str
    """KonText attribute name (without flags)"""

    expr: str
    """Pando's field expression"""

    is_range: bool
    """the field reads more than one position (its tokens are joined by a space)"""

    is_struct: bool


def translate_freq_crit(crit: str, corp: FqsKCorpus) -> List[FreqField]:
    """
    Manatee frequency criterion (e.g. 'word/i -1<0~-2<0 doc.genre 0') => Pando's freq fields
    """
    items = crit.split()
    if len(items) % 2 == 1:  # Manatee: a missing context means the KWIC start
        items.append('0')
    ans = []
    for i in range(0, len(items), 2):
        attr, _, flags = items[i].partition('/')
        ctx = items[i + 1]
        if '.' in attr:
            if ctx.split('~')[0] not in ('0', '0<0', '-0<0'):
                raise UnsupportedBackendFeature(
                    'Structural attributes are supported only at the KWIC start by the search backend')
            ans.append(FreqField(attr=attr, expr=program_attr(attr, corp), is_range=False, is_struct=True))
            continue
        if attr not in corp.get_posattrs():
            raise UnsupportedBackendFeature(
                f'Frequency criterion "{items[i]}" is not supported by the search backend')
        pflags = ''.join(f for m, f in (('i', 'c'), ('r', 'r')) if m in flags)
        beg, end = ctx_range(ctx)
        expr = program_attr(attr, corp) + (f' %{pflags}' if pflags else '') + f' on {beg}..{end}'
        ans.append(FreqField(attr=attr, expr=expr, is_range=beg != end, is_struct=False))
    return ans


def _is_empty(word: List[Dict[str, str]], fields: List[FreqField]) -> bool:
    # Manatee: '' or ===NONE===; Pando: '_' for a structure without the attribute
    if len(word) != 1:
        return False
    return word[0]['n'] in ('', '===NONE===') or (fields[0].is_struct and word[0]['n'] == '_')


class FqsFreqService(FreqService):

    def __init__(self, client: PandoClient, get_corpus: GetCorpusFn):
        self._client = client
        self._get_corpus = get_corpus

    async def _freq_dist(
            self, corp: FqsKCorpus, recipe: PandoRecipe, crit: str, user_id: Optional[int], limit: int,
            sortkey: str, rel_mode: int, collator_locale: str) -> (FreqData, int):
        """
        An equivalent of PyConc.xfreq_dist

        returns: frequency data, concordance size
        """
        fields = translate_freq_crit(crit, corp)
        ans = await self._client.post(
            corp.corpname, '/run',
            dict(
                recipe.request_base(),
                cql=recipe.program(f'freq {HITS_SET} by {", ".join(f.expr for f in fields)}')),
            user_id=user_id)
        conc_size = int(ans.get('total_matches', 0))
        rows: List[Dict[str, Any]] = ans.get('rows', [])
        if len(rows) == 0:
            return FreqData(Head=[], Items=[], SkippedEmpty=False, NoRelSorting=True, Size=0), conc_size

        def label(attr):
            return corp.get_conf(f'{attr}.LABEL') or attr

        head: List[Dict[str, Any]] = [dict(n=label(f.attr), s=float(i)) for i, f in enumerate(fields)]
        head.append(dict(n='Freq', s='freq', title='Frequency'))
        head.append(dict(
            n='i.p.m.',
            title='instances per million positions (refers to the respective category)',
            s='rel'))

        has_empty_item = False
        lines: List[FreqItem] = []
        for row in rows:
            freq = int(row.get('count', 0))
            if freq < limit:
                continue
            word = []
            for field, value in zip(fields, str(row.get('key', '')).split('\t')):
                # Manatee separates tokens of a multi-position value by two spaces
                word.append({'n': value.replace(' ', '  ') if field.is_range else value})
            if _is_empty(word, fields):
                has_empty_item = True
                continue
            if rel_mode == 0:
                norm = int(row.get('subcorpus_size') or corp.search_size)
            else:
                norm = corp.search_size
            if norm == 0:
                continue
            lines.append(FreqItem(Word=word, freq=freq, norm=norm, rel=round(freq / norm * 1e6, 3)))

        if limit == 0 and len(fields) == 1 and fields[0].is_struct:
            used = set(line.Word[0]['n'] for line in lines)
            values = await show_values(self._client, corp.corpname, fields[0].expr, MAX_ZERO_FREQ_VALUES)
            for v in values.get('values', []):
                if v['value'] not in used and v['value'] != '_':
                    lines.append(FreqItem(Word=[{'n': v['value']}], freq=0, rel=0, norm=0))

        try:
            int_sortkey = int(sortkey)
        except ValueError:
            int_sortkey = None
        if lines and int_sortkey is not None and 0 <= int_sortkey < len(lines[0].Word):
            lines = l10n.sort(lines, loc=collator_locale, key=lambda v: v.Word[int_sortkey]['n'])
        else:
            if sortkey not in ('freq', 'rel'):
                sortkey = 'freq'
            lines = sorted(lines, key=lambda v: getattr(v, sortkey), reverse=True)
        data = FreqData(
            Head=head, Items=lines, SkippedEmpty=has_empty_item, NoRelSorting=bool(rel_mode), Size=len(lines))
        return data, conc_size

    async def _calculate_all(self, args: FreqCalcArgs) -> FreqCalcResult:
        if args.subcname:
            raise UnsupportedBackendFeature('Subcorpora are not supported by the search backend "fqs" yet')
        if args.cutoff:
            raise UnsupportedBackendFeature('Concordance size limit (cutoff) is not supported by the search backend')
        corp = await self._get_corpus(args.corpname)
        recipe = translate_ops(args.q, corp)
        freqs = []
        conc_size = 0
        for crit in args.fcrit:
            data, conc_size = await self._freq_dist(
                corp, recipe, crit, args.user_id, args.flimit, args.freq_sort, args.rel_mode,
                args.collator_locale)
            freqs.append(data)
        logging.getLogger(__name__).debug(f'Pando freqs {args.fcrit} for {args.q}: {[f.Size for f in freqs]}')
        return FreqCalcResult(freqs=freqs, conc_size=conc_size)

    async def calculate_raw(self, args):
        return await stored_to_fs(self._calculate_all)(args)

    async def calculate(self, args):
        if args.fcrit and len(args.fcrit) > 1 and args.fpage > 1:
            raise CalcArgsAssertionError('multi-block frequency calculation does not support pagination')
        calc_result, _ = find_cached_result(args)
        if calc_result is None:
            calc_result = await self.calculate_raw(args)
            if calc_result.fs_stored_data:
                calc_result, _ = find_cached_result(args)
                if calc_result is None:
                    raise UnsupportedBackendFeature('Failed to store a frequency distribution')
        return format_freqs_page(args, calc_result)

    async def calculate_2d(self, args):
        """
        An equivalent of bgcalc.freqs.Freq2DCalculation
        """
        if args.subcorpus_id:
            raise UnsupportedBackendFeature('Subcorpora are not supported by the search backend "fqs" yet')
        if args.cutoff:
            raise UnsupportedBackendFeature('Concordance size limit (cutoff) is not supported by the search backend')
        corp = await self._get_corpus(args.corpname)
        recipe = translate_ops(args.q, corp)
        fields = translate_freq_crit(args.fcrit, corp)
        if len(fields) > 2:
            raise UserReadableException('Exactly two attributes (either positional or structural) can be used')
        ans = await self._client.post(
            corp.corpname, '/run',
            dict(
                recipe.request_base(),
                cql=recipe.program(f'freq {HITS_SET} by {", ".join(f.expr for f in fields)}')),
            user_id=args.user_id)
        struct_idx = [i for i, f in enumerate(fields) if f.is_struct]
        norms_calc = None
        if len(struct_idx) == 1:
            struct, attr = fields[struct_idx[0]].attr.split('.', 1)
            norms_calc = FqsStructNormsCalc(self._client, corp, struct, 'tokens')
        mans = []
        for row in ans.get('rows', []):
            words = tuple(str(row.get('key', '')).split('\t'))
            freq = int(row.get('count', 0))
            if freq < 1:
                continue
            if len(struct_idx) == 2:
                norm = 1e6
            elif norms_calc:
                norm = await norms_calc.compute_norm(attr, words[struct_idx[0]])
            else:
                norm = corp.size
            if norm == 0:
                continue
            mans.append((words, freq, norm))
        result = filter_ct_dist(mans, args.ctminfreq_type, args.ctminfreq, args.max_result_size)
        return dict(data=result, size=len(result))

    def dispersion(self, conc, resolution):
        raise UnsupportedBackendFeature('Dispersion is not supported by the search backend yet')
