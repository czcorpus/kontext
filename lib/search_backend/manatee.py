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

import os
from typing import Dict, List, Tuple

import aiofiles.os

from .abstract import (
    BACKEND_MANATEE, BackendCapabilities, CalcTask, CollService, ConcCalcStatus, ConcordanceService, ConcQuery,
    DetailService, FreqService, KeywordsService, ListCalcResult, SearchBackend, SubcorpusService, TextTypesService,
    WordlistService)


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

    async def get_stored_size(self, corp, q, cutoff):
        import plugins
        cache_map = plugins.runtime.CONC_CACHE.instance.get_mapping(corp)
        return await cache_map.get_stored_size(corp.cache_key, tuple(q), cutoff)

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

    async def dispersion(self, conc, resolution):
        from conclib.freq import dispersion_bins
        conc_begs, _ = conc.xdistribution([0] * resolution, 101)
        return dispersion_bins(list(conc_begs), conc.size())


class ManateeCollService(CollService):
    """
    Collocations are calculated by Manatee in workers and cached
    in the file system (see bgcalc.coll_calc).
    """

    async def calculate(self, args):
        from bgcalc.coll_calc import calculate_colls
        return await calculate_colls(args)


class ManateeDetailService(DetailService):

    async def detail_context(
            self, corp, pos, hitlen=1, detail_left_ctx=40, detail_right_ctx=40, attrs=None, structs='',
            detail_ctx_incr=60):
        import conclib
        return conclib.get_detail_context(
            corp=corp, pos=pos, hitlen=hitlen, detail_left_ctx=detail_left_ctx, detail_right_ctx=detail_right_ctx,
            attrs=attrs, structs=structs, detail_ctx_incr=detail_ctx_incr)

    async def full_ref(self, corp, pos):
        import conclib
        return conclib.get_full_ref(corp=corp, pos=pos)

    async def token_attrs(self, corp, pos, num_tokens, attrs):
        import manatee
        ans = {}
        for attr in attrs:
            if attr and '.' not in attr:
                mattr = corp.get_attr(attr)
                ans[attr] = ' '.join(mattr.pos2str(pos + i) for i in range(num_tokens)).strip()
        refs = [x for x in attrs if x and '.' in x]
        if len(refs) > 0:
            refs_mapping = {}
            for n in refs:
                lab = corp.get_conf(f'{n}.LABEL')
                refs_mapping[lab if lab else n] = n
                ans[n] = ''
            conc = manatee.Concordance(corp.unwrap(), '[#{}]'.format(int(pos)), 1, -1)
            conc.sync()
            rs = conc.RS(True, 0, 0)
            kl = manatee.KWICLines(corp.unwrap(), rs, '-1', '1', 'word', '', '', ','.join(refs))
            if kl.nextline():
                for kv in kl.get_refs().split(','):
                    if '=' in kv:
                        k, v = kv.split('=', 1)
                        k = refs_mapping.get(k)
                        if k:
                            ans[k] = v
        return ans

    async def matching_structattr(self, corp, struct, attr, val, search_attr):
        import corplib
        return corplib.matching_structattr(corp, struct, attr, val, search_attr)


class ManateeTextTypesService(TextTypesService):

    async def values(self, corp, subcorpattrs, maxlistsize, shrink_list=(), collator_locale=None):
        import corplib
        return corplib.texttype_values(
            corp=corp, subcorpattrs=subcorpattrs, maxlistsize=maxlistsize, shrink_list=shrink_list,
            collator_locale=collator_locale)

    def norms_calc(self, corp, structname, subcnorm):
        from texttypes.norms import StructNormsCalc
        return StructNormsCalc(corp, structname, subcnorm)


def _subc_root() -> str:
    import settings
    return settings.get('corpora', 'subcorpora_dir')


class ManateeSubcorpusService(SubcorpusService):
    """
    Subcorpora are stored as Manatee .subc files in the 'corpora.subcorpora_dir'
    directory. A subcorpus defined by a single text types structure is created
    directly (fast), other variants (CQL, within, multiple structures, aligned corpora)
    are created by a worker from a respective concordance (see bgcalc.subc_calc).
    """

    @staticmethod
    def _data_path(subc_id) -> str:
        return os.path.join(_subc_root(), subc_id.data_path)

    async def create(
            self, corp, subc_id, specification, tt_query, author, replace_existing=False, time_limit=None):
        import bgcalc
        import plugins
        import settings
        from corplib import CorpusFactory
        from corplib.subcorpus import create_subcorpus

        full_path = self._data_path(subc_id)
        data_dir = os.path.dirname(full_path)
        if await aiofiles.os.path.isdir(data_dir):
            if replace_existing:
                for item in await aiofiles.os.listdir(data_dir):
                    await aiofiles.os.unlink(os.path.join(data_dir, item))
        else:
            await aiofiles.os.makedirs(data_dir)

        if tt_query and len(tt_query) == 1 and not specification.has_aligned_corpora():
            await create_subcorpus(full_path, corp, tt_query[0][0], tt_query[0][1])
            subc = await CorpusFactory(_subc_root()).get_corpus(subc_id, no_cache_read=True)
            with plugins.runtime.SUBC_STORAGE as sr:
                await sr.create(
                    ident=subc_id.id,
                    author=author,
                    size=subc.search_size,
                    public_description=specification.description,
                    data=specification)
            return None
        worker = bgcalc.calc_backend_client(settings)
        res = await worker.send_task(
            'create_subcorpus',
            object.__class__,
            (author, specification, subc_id, full_path),
            time_limit=time_limit)
        return CalcTask(ident=res.id, status=res.status)

    async def delete_data(self, subc_id):
        await aiofiles.os.unlink(self._data_path(subc_id))


async def _send_worker_task(name: str, args: Tuple):
    import bgcalc
    import settings
    worker = bgcalc.calc_backend_client(settings)
    return await worker.send_task(name, object.__class__, args=args)


async def _handle_worker_result(bg_result, user_id: int, attrname: str) -> ListCalcResult:
    """
    Process a result of a word list/keywords worker task. In case a subcorpus
    misses its frequency files (.frq etc.), their calculation is started.
    """
    from bgcalc.freqs import build_arf_db
    from corplib import CorpusFactory
    from corplib.abstract import SubcorpusIdent
    from corplib.errors import MissingSubCorpFreqFile

    if isinstance(bg_result, MissingSubCorpFreqFile):
        corp = await CorpusFactory(_subc_root()).get_corpus(
            bg_result.corpname
            if bg_result.usesubcorp is None else
            SubcorpusIdent(bg_result.usesubcorp, bg_result.corpname))
        data_calc = await build_arf_db(user_id, corp, attrname)
        if type(data_calc) is list:
            return ListCalcResult(aux_data_tasks=data_calc)
        return ListCalcResult(aux_data_calc_running=True)
    elif isinstance(bg_result, Exception):
        raise bg_result
    return ListCalcResult()


class ManateeWordlistService(WordlistService):
    """
    Word lists are calculated by a worker (see worker.general.get_wordlist)
    """

    async def calculate(self, corp, form, user_id):
        async_res = await _send_worker_task('get_wordlist', (corp.portable_ident, form.to_dict(), corp.size))
        return await _handle_worker_result(await async_res.get(), user_id, form.wlattr)

    async def submit(self, corp, form):
        async_res = await _send_worker_task('get_wordlist', (corp.portable_ident, form.to_dict(), corp.size))
        return CalcTask(ident=async_res.id, status=async_res.status)

    async def aux_data_status(self, corp, attrname):
        from bgcalc.freqs import build_arf_db_status
        return await build_arf_db_status(corp, attrname)


class ManateeKeywordsService(KeywordsService):
    """
    Keywords are calculated by a worker (see worker.general.get_keywords)
    """

    @staticmethod
    def _ref_corp_ident(form):
        from corplib.abstract import SubcorpusIdent
        return SubcorpusIdent(form.ref_usesubcorp, form.ref_corpname) if form.ref_usesubcorp else form.ref_corpname

    async def calculate(self, corp, form, user_id, max_items):
        async_res = await _send_worker_task(
            'get_keywords', (corp.portable_ident, self._ref_corp_ident(form), form.to_dict(), max_items))
        return await _handle_worker_result(await async_res.get(), user_id, form.wlattr)

    async def submit(self, corp, form, max_items):
        async_res = await _send_worker_task(
            'get_keywords', (corp.portable_ident, self._ref_corp_ident(form), form.to_dict(), max_items))
        return CalcTask(ident=async_res.id, status=async_res.status)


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

    _subcorpora = ManateeSubcorpusService()

    _wordlist = ManateeWordlistService()

    _keywords = ManateeKeywordsService()

    def __init__(self, ident: str = BACKEND_MANATEE):
        self._ident = ident

    @property
    def ident(self) -> str:
        return self._ident

    @property
    def backend_type(self) -> str:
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

    @property
    def subcorpora(self) -> SubcorpusService:
        return self._subcorpora

    @property
    def wordlist(self) -> WordlistService:
        return self._wordlist

    @property
    def keywords(self) -> KeywordsService:
        return self._keywords
