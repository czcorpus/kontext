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
Frequency distributions calculated by MQuery (/freqs-ml).

KonText's frequency criteria (Manatee notation, e.g. 'lemma/i 0~0>0 tag 1>0')
are translated into MQuery's frequency levels. MQuery returns a whole
distribution which is stored (and paginated) the same way as Manatee's
results (see bgcalc.freqs.storage).
"""

import logging
from typing import Any, Awaitable, Callable, Dict, List

import l10n
from action.errors import UserReadableException
from bgcalc.errors import CalcArgsAssertionError
from bgcalc.freqs import filter_ct_dist, format_freqs_page
from bgcalc.freqs.storage import find_cached_result, stored_to_fs
from bgcalc.freqs.types import FreqCalcArgs, FreqCalcResult
from conclib.freq import FreqData, FreqItem, dispersion_bins

from ..abstract import FreqService, UnsupportedBackendFeature
from .client import MQueryClient
from .conc import MQueryConcordanceService, translate_ops
from .corpus import MQueryKCorpus
from .texttypes import MQueryStructNormsCalc

MAX_ITEMS = 10_000_000

GetCorpusFn = Callable[..., Awaitable[MQueryKCorpus]]


def translate_freq_crit(crit: str) -> List[Dict[str, Any]]:
    """
    Manatee frequency criterion (e.g. 'word/i -1<0~-2<0 doc.genre 0') => MQuery's frequency levels
    """
    items = crit.split()
    if len(items) % 2 == 1:  # Manatee: a missing context means the KWIC start
        items.append('0')
    ans = []
    for i in range(0, len(items), 2):
        attr, _, flags = items[i].partition('/')
        if set(flags) - set('ie'):  # 'e' is used by KonText's multi-level freqs form (no effect)
            raise UnsupportedBackendFeature(
                f'Frequency criterion "{items[i]}" is not supported by the search backend')
        level = dict(attr=attr, ctx=items[i + 1])
        if 'i' in flags:
            level['ignoreCase'] = True
        ans.append(level)
    return ans


def kontext_values(values: List[str], levels: List[Dict[str, Any]]) -> List[str]:
    """
    MQuery separates tokens of a multi-position value (a range context, e.g. '1>0~2>0')
    by a single space while Manatee (and KonText which e.g. creates filters from the values)
    uses two spaces.
    """
    return [v.replace(' ', '  ') if '~' in lev['ctx'] else v for v, lev in zip(values, levels)]


def _is_empty(values: List[str]) -> bool:
    return len(values) == 1 and values[0] in ('', '===NONE===')


class MQueryFreqService(FreqService):

    def __init__(self, client: MQueryClient, get_corpus: GetCorpusFn):
        self._client = client
        self._get_corpus = get_corpus

    async def _fetch(self, corp: MQueryKCorpus, q, levels: List[Dict[str, Any]], flimit: int) -> Dict[str, Any]:
        return await self._client.post(
            '/freqs-ml', corp.corpname,
            dict(MQueryConcordanceService.request_base(corp, translate_ops(q, corp)),
                 levels=levels, flimit=max(1, flimit), maxItems=MAX_ITEMS))

    async def _freq_dist(
            self, corp: MQueryKCorpus, q, crit: str, limit: int, sortkey: str, rel_mode: int,
            collator_locale: str) -> (FreqData, int):
        """
        An equivalent of PyConc.xfreq_dist

        returns: frequency data, concordance size
        """
        levels = translate_freq_crit(crit)
        ans = await self._fetch(corp, q, levels, limit)
        conc_size = int(ans.get('concSize', 0))
        items: List[Dict[str, Any]] = ans.get('items') or []
        if len(items) == 0:
            return FreqData(Head=[], Items=[], SkippedEmpty=False, NoRelSorting=True, Size=0), conc_size

        def label(attr):
            return corp.get_conf(f'{attr}.LABEL') or attr

        head: List[Dict[str, Any]] = [dict(n=label(lev['attr']), s=float(i)) for i, lev in enumerate(levels)]
        head.append(dict(n='Freq', s='freq', title='Frequency'))
        head.append(dict(
            n='i.p.m.',
            title='instances per million positions (refers to the respective category)',
            s='rel'))

        has_empty_item = False
        lines: List[FreqItem] = []
        for item in items:
            freq = int(item.get('freq', 0))
            if freq < limit:
                continue
            values = kontext_values(item.get('values') or [], levels)
            if _is_empty(values):
                has_empty_item = True
                continue
            norm = int(item.get('base') or corp.search_size) if rel_mode == 0 else corp.search_size
            if norm == 0:
                continue
            lines.append(FreqItem(
                Word=[{'n': v} for v in values], freq=freq, norm=norm, rel=round(freq / norm * 1e6, 3)))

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
        if args.cutoff:
            raise UnsupportedBackendFeature('Concordance size limit (cutoff) is not supported by the search backend')
        corp = await self._get_corpus(args.corpname, subcorpus=args.subcname)
        freqs = []
        conc_size = 0
        for crit in args.fcrit:
            data, conc_size = await self._freq_dist(
                corp, args.q, crit, args.flimit, args.freq_sort, args.rel_mode, args.collator_locale)
            freqs.append(data)
        logging.getLogger(__name__).debug(f'MQuery freqs {args.fcrit} for {args.q}: {[f.Size for f in freqs]}')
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
        if args.cutoff:
            raise UnsupportedBackendFeature('Concordance size limit (cutoff) is not supported by the search backend')
        corp = await self._get_corpus(args.corpname, subcorpus=args.subcorpus_id)
        levels = translate_freq_crit(args.fcrit)
        if len(levels) > 2:
            raise UserReadableException('Exactly two attributes (either positional or structural) can be used')
        ans = await self._fetch(corp, args.q, levels, 1)
        struct_idx = [i for i, lev in enumerate(levels) if '.' in lev['attr']]
        norms_calc = None
        if len(struct_idx) == 1:
            struct, attr = levels[struct_idx[0]]['attr'].split('.', 1)
            norms_calc = MQueryStructNormsCalc(self._client, corp, struct, 'tokens')
        mans = []
        for item in ans.get('items') or []:
            words = tuple(kontext_values(item.get('values') or [], levels))
            freq = int(item.get('freq', 0))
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

    async def dispersion(self, conc, resolution):
        """
        MQuery provides Manatee's Concordance::distribution data, so the same
        (Manatee-compatible) computation of bins is used as with Manatee.
        """
        ans = await self._client.post(
            '/conc-distribution', conc.corp.corpname,
            dict(MQueryConcordanceService.request_base(conc.corp, conc.ops), resolution=resolution))
        return dispersion_bins([int(x) for x in ans.get('begs') or [0] * resolution], int(ans.get('concSize', 0)))
