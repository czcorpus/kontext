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
    BACKEND_MANATEE, BackendCapabilities, ConcCalcStatus, ConcordanceService, ConcQuery, SearchBackend)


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


class ManateeBackend(SearchBackend):
    """
    The default search backend based on the Manatee library.
    Supports all the KonText features.
    """

    _capabilities = BackendCapabilities()

    _conc = ManateeConcordanceService()

    @property
    def ident(self) -> str:
        return BACKEND_MANATEE

    @property
    def capabilities(self) -> BackendCapabilities:
        return self._capabilities

    @property
    def conc(self) -> ConcordanceService:
        return self._conc
