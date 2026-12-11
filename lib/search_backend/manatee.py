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
Manatee search backend. It wraps KonText's original Manatee-based
modules (conclib, bgcalc.conc, kwiclib). Those are imported lazily
as they (indirectly) depend on corplib which depends on this package.
"""

from typing import Dict, List, Tuple

from .abstract import (
    BACKEND_MANATEE, BackendCapabilities, CollService, ConcCalcStatus, ConcordanceService, ConcQuery, DetailService,
    FreqService, SearchBackend, TextTypesService)


class ManateeConcordanceService(ConcordanceService):
    """
    Concordances are calculated by Manatee (either in the web server
    process or in a worker) and cached as Manatee .conc files
    (see the conc_cache plug-in).
    """

    async def get_conc(
            self, corp, user_id, q=None, fromp=0, pagesize=0, asnc=0, handle_as_slow_query=False, cutoff=0):
        from conclib.search import get_conc
        return await get_conc(
            corp=corp, user_id=user_id, q=q, fromp=fromp, pagesize=pagesize, asnc=asnc,
            handle_as_slow_query=handle_as_slow_query, cutoff=cutoff)

    async def require_existing_conc(self, corp, q, cutoff):
        from bgcalc.conc import require_existing_conc
        return await require_existing_conc(corp=corp, q=q, cutoff=cutoff)

    async def get_calc_status(self, corp, q: ConcQuery, cutoff: int) -> ConcCalcStatus:
        import plugins
        import settings
        from action.errors import NotFoundException
        from bgcalc import calc_backend_client
        from bgcalc.conc import cancel_conc_task
        from bgcalc.errors import CalcTaskNotFoundError

        cache_map = plugins.runtime.CONC_CACHE.instance.get_mapping(corp)
        q = tuple(q)
        try:
            cache_status = await cache_map.get_calc_status(corp.cache_key, q, cutoff)
            if cache_status is None:  # conc is not cached nor calculated
                raise NotFoundException('Concordance calculation is lost')
            elif not cache_status.finished and cache_status.task_id:
                # we must also test directly a respective task as it might have been killed
                # and thus failed to store info to cache metadata
                worker = calc_backend_client(settings)
                err = worker.get_task_error(cache_status.task_id)
                if err is not None:
                    raise err
            elif cache_status.normalized_error is not None:
                raise cache_status.normalized_error
            return ConcCalcStatus(
                finished=cache_status.finished,
                concsize=cache_status.concsize,
                fullsize=cache_status.fullsize,
                relconcsize=cache_status.relconcsize,
                arf=cache_status.arf)
        except CalcTaskNotFoundError as ex:
            await cancel_conc_task(cache_map, corp.cache_key, q, cutoff)
            raise NotFoundException(f'Concordance calculation is lost: {ex}')
        except Exception as ex:
            await cancel_conc_task(cache_map, corp.cache_key, q, cutoff)
            raise ex

    def kwic(self, corp, conc, all_corp_merged_posattrs: Dict[str, List[Tuple[str, bool]]]):
        from kwiclib import Kwic
        return Kwic(corp, conc, all_corp_merged_posattrs)


class ManateeFreqService(FreqService):
    """
    Frequency distributions are calculated by Manatee in workers
    and cached in the file system (see bgcalc.freqs).
    """

    async def calculate(self, args):
        from bgcalc.freqs import calculate_freqs
        return await calculate_freqs(args)

    async def calculate_raw(self, args):
        from bgcalc.freqs import calculate_freqs_bg
        return await calculate_freqs_bg(args)

    async def calculate_2d(self, args):
        from bgcalc.freqs import calculate_freq2d
        return await calculate_freq2d(args)

    def dispersion(self, conc, resolution):
        from conclib.freq import FreqDispersionBin
        conc_begs, _ = conc.xdistribution([0] * resolution, 101)
        abs_freq = []
        last_valid_item = None
        for beg in reversed(conc_begs):
            # if beg is 0, it means there are no concordances in the bin
            if beg > 0:
                if last_valid_item is None:
                    abs_freq.append(int(conc.size()) - beg)
                else:
                    # `last_valid_item - beg` is number of concordances
                    # between beginnig of last non empty bin and the beginning of current bin
                    # (for cycle is going backwards)
                    abs_freq.append(last_valid_item - beg)
                last_valid_item = beg
            else:
                abs_freq.append(0)
        return [
            FreqDispersionBin(
                100 * i / len(conc_begs),
                100 * (i + 0.5) / len(conc_begs),
                100 * (i + 1) / len(conc_begs),
                freq,
            ) for i, freq in enumerate(reversed(abs_freq))
        ]


class ManateeCollService(CollService):
    """
    Collocations are calculated by Manatee in workers and cached
    in the file system (see bgcalc.coll_calc).
    """

    async def calculate(self, args):
        from bgcalc.coll_calc import calculate_colls
        return await calculate_colls(args)


class ManateeDetailService(DetailService):

    def detail_context(
            self, corp, pos, hitlen=1, detail_left_ctx=40, detail_right_ctx=40, attrs=None, structs='',
            detail_ctx_incr=60):
        import conclib
        return conclib.get_detail_context(
            corp=corp, pos=pos, hitlen=hitlen, detail_left_ctx=detail_left_ctx, detail_right_ctx=detail_right_ctx,
            attrs=attrs, structs=structs, detail_ctx_incr=detail_ctx_incr)

    def full_ref(self, corp, pos):
        import conclib
        return conclib.get_full_ref(corp=corp, pos=pos)

    def matching_structattr(self, corp, struct, attr, val, search_attr):
        import corplib
        return corplib.matching_structattr(corp, struct, attr, val, search_attr)


class ManateeTextTypesService(TextTypesService):

    def values(self, corp, subcorpattrs, maxlistsize, shrink_list=(), collator_locale=None):
        import corplib
        return corplib.texttype_values(
            corp=corp, subcorpattrs=subcorpattrs, maxlistsize=maxlistsize, shrink_list=shrink_list,
            collator_locale=collator_locale)

    def norms_calc(self, corp, structname, subcnorm):
        from texttypes.norms import StructNormsCalc
        return StructNormsCalc(corp, structname, subcnorm)


class ManateeBackend(SearchBackend):
    """
    The default search backend based on the Manatee library.
    Supports all the KonText features.
    """

    _capabilities = BackendCapabilities()

    _conc = ManateeConcordanceService()

    _freqs = ManateeFreqService()

    _colls = ManateeCollService()

    _detail = ManateeDetailService()

    _texttypes = ManateeTextTypesService()

    @property
    def ident(self) -> str:
        return BACKEND_MANATEE

    @property
    def capabilities(self) -> BackendCapabilities:
        return self._capabilities

    @property
    def conc(self) -> ConcordanceService:
        return self._conc

    @property
    def freqs(self) -> FreqService:
        return self._freqs

    @property
    def colls(self) -> CollService:
        return self._colls

    @property
    def detail(self) -> DetailService:
        return self._detail

    @property
    def texttypes(self) -> TextTypesService:
        return self._texttypes
