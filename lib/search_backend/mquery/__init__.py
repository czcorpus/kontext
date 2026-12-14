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
The MQuery search backend (https://github.com/czcorpus/mquery). Configuration
(see search_backend/__init__.py):

    <search_backends>
        <backends>
            <item id="mquery" type="mquery" url="http://localhost:8082" timeout_secs="60" conc_cache_ttl="10m" />
        </backends>
    </search_backends>

The optional conc_cache_ttl asks MQuery to store calculated concordances
(the MQuery-Conc-Cache header) so further pages, frequencies etc. of
a concordance do not have to calculate it again.
"""

import asyncio
import time
from typing import Dict, Tuple

from ..abstract import (
    ALL_CONC_OPS, BACKEND_MQUERY, BackendCapabilities, CollService, ConcordanceService, DetailService,
    FreqService, KeywordsService, SearchBackend, SubcorpusService, TextTypesService, UnsupportedBackendFeature,
    WordlistService)
from .client import MQueryClient, MQueryClientConf
from .colls import SUPPORTED_MEASURES as COLL_MEASURES
from .colls import MQueryCollService
from .conc import SUPPORTED_OPS, MQueryConcordanceService
from .detail import MQueryDetailService
from .corpus import MQueryCorpusInfo, MQueryKCorpus, MQueryKSubcorpus
from .freqs import MQueryFreqService
from .subcorpus import MQuerySubcorpusService
from .wordlist import MQueryWordlistService
from .texttypes import MQueryTextTypesService

INFO_CACHE_TTL_SECS = 300


def client_conf_from_params(ident: str, params: Dict[str, str]) -> MQueryClientConf:
    if not params.get('url'):
        raise ValueError(f'Search backend "{ident}" has no url configured')
    return MQueryClientConf(
        url=params['url'].strip(),
        timeout_secs=float(params.get('timeout_secs') or 60),
        conc_cache_ttl=params.get('conc_cache_ttl') or None)


class _Unsupported:
    """
    A placeholder for a service the backend does not provide (yet).
    Any access to the service's functions raises UnsupportedBackendFeature.
    """

    def __init__(self, name: str, backend_id: str):
        self._name = name
        self._backend_id = backend_id

    def __getattr__(self, item):
        raise UnsupportedBackendFeature(
            f'Function "{self._name}" is not supported by the search backend "{self._backend_id}"')


class MQueryBackend(SearchBackend):

    _capabilities = BackendCapabilities(
        conc_ops=frozenset(SUPPORTED_OPS & ALL_CONC_OPS),
        aligned_corpora=False,
        freqs=True,
        collocations=True,
        coll_measures=COLL_MEASURES,
        dispersion=True,
        wordlist=True,
        keywords=False,
        pquery=True,
        subcorpora=True,
        line_groups=False)

    def __init__(self, ident: str, conf: MQueryClientConf):
        self._ident = ident
        self._client = MQueryClient(conf)
        self._conc = MQueryConcordanceService(self._client)
        self._texttypes = MQueryTextTypesService(self._client)
        self._freqs = MQueryFreqService(self._client, self.get_corpus)
        self._colls = MQueryCollService(self._client, self._conc, self.get_corpus)
        self._subcorpora = MQuerySubcorpusService(self._client)
        self._detail = MQueryDetailService(self._client)
        self._wordlist = MQueryWordlistService(self._client)
        self._corp_info_cache: Dict[str, Tuple[float, MQueryCorpusInfo]] = {}

    @property
    def client(self) -> MQueryClient:
        return self._client

    async def get_corpus(self, corpname: str, no_cache_read: bool = False, subcorpus=None) -> MQueryKCorpus:
        """
        Get a corpus (or a subcorpus) served by MQuery.

        Args:
            corpname: a corpus ID
            no_cache_read: if True, corpus info is fetched from MQuery even if cached
            subcorpus: an optional subcorpus - either an ID, a SubcorpusIdent or a SubcorpusRecord
        """
        corp = await self._get_whole_corpus(corpname, no_cache_read)
        if not subcorpus:
            return corp
        return await self._get_subcorpus(corp, subcorpus)

    @staticmethod
    async def _get_subcorpus(corp: MQueryKCorpus, subcorpus) -> MQueryKSubcorpus:
        import plugins
        from corplib.subcorpus import SubcorpusRecord

        record = subcorpus
        if not isinstance(record, SubcorpusRecord):
            subc_id = subcorpus if isinstance(subcorpus, str) else subcorpus.id
            with plugins.runtime.SUBC_STORAGE as sr:
                record = await sr.get_info(subc_id)
            if record is None:
                raise UnsupportedBackendFeature(f'Subcorpus {subc_id} not found')
        if record.aligned:
            raise UnsupportedBackendFeature(
                f'Subcorpora with aligned corpora are not supported by the search backend "{corp.backend_id}"')
        return MQueryKSubcorpus(corp, record)

    async def _get_whole_corpus(self, corpname: str, no_cache_read: bool) -> MQueryKCorpus:
        cached = self._corp_info_cache.get(corpname)
        if cached and not no_cache_read and time.time() - cached[0] < INFO_CACHE_TTL_SECS:
            info = cached[1]
        else:
            info_ans, reg_ans = await asyncio.gather(
                self._client.get('/info', corpname), self._client.get('/registry', corpname))
            info = MQueryCorpusInfo(info_ans, reg_ans.get('registry') or {})
            self._corp_info_cache[corpname] = (time.time(), info)
        return MQueryKCorpus(corpname, info, backend_id=self._ident)

    @property
    def ident(self) -> str:
        return self._ident

    @property
    def backend_type(self) -> str:
        return BACKEND_MQUERY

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
        return _Unsupported('keywords', self._ident)
