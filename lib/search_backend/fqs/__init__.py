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
The Pando search backend (Pando reached via the FQS server or directly
via pando-server). Configuration (see search_backend/__init__.py):

    <search_backends>
        <backends>
            <item id="pando" type="fqs" url="http://localhost:8787" jwt_secret="..." timeout_secs="60" />
            <item id="pando-dev" type="pando" url="http://localhost:8765" />  <!-- a direct pando-server -->
        </backends>
    </search_backends>

Queries (incl. the parts KonText generates - text types, filters) are sent
in Pando's own language "pando-cql". With query_language="manatee-cql",
they are read as Manatee CQL instead.
"""

import asyncio
import logging
import time
from typing import Dict, Optional, Tuple

from ..abstract import (
    ALL_CONC_OPS, BACKEND_FQS, BACKEND_PANDO, QUERY_LANG_MANATEE, QUERY_LANG_PANDO, BackendCapabilities, CollService, ConcordanceService, DetailService, FreqService,
    KeywordsService, SearchBackend, SubcorpusService, TextTypesService, UnsupportedBackendFeature, WordlistService)
from .client import PandoClient, PandoClientConf
from .conc import SUPPORTED_OPS, FqsConcordanceService
from .corpus import INFO_CACHE_TTL_SECS, FqsKCorpus, FqsKSubcorpus, PandoCorpusInfo
from .colls import SUPPORTED_MEASURES as COLL_MEASURES
from .colls import FqsCollService
from .detail import FqsDetailService
from .freqs import FqsFreqService
from .subcorpus import FqsSubcorpusService, pando_definition
from .texttypes import FqsTextTypesService

SUPPORTED_QUERY_LANGUAGES = (QUERY_LANG_PANDO, QUERY_LANG_MANATEE)


def client_conf_from_params(ident: str, backend_type: str, params: Dict[str, str]) -> PandoClientConf:
    if not params.get('url'):
        raise ValueError(f'Search backend "{ident}" has no url configured')
    query_language = (params.get('query_language') or QUERY_LANG_PANDO).strip()
    if query_language not in SUPPORTED_QUERY_LANGUAGES:
        raise ValueError(
            f'Search backend "{ident}": unsupported query_language "{query_language}" '
            f'(supported: {", ".join(SUPPORTED_QUERY_LANGUAGES)})')
    return PandoClientConf(
        url=params['url'].strip(),
        is_fqs=backend_type == BACKEND_FQS,
        jwt_secret=params.get('jwt_secret') or None,
        timeout_secs=float(params.get('timeout_secs') or 60),
        query_language=query_language)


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


class FqsBackend(SearchBackend):

    _capabilities = BackendCapabilities(
        conc_ops=frozenset(SUPPORTED_OPS & ALL_CONC_OPS),
        aligned_corpora=False,
        freqs=True,
        collocations=True,
        coll_measures=COLL_MEASURES,
        dispersion=False,
        wordlist=False,
        keywords=False,
        pquery=True,
        subcorpora=True,
        line_groups=False)

    def __init__(self, ident: str, conf: PandoClientConf):
        self._ident = ident
        self._type = BACKEND_FQS if conf.is_fqs else BACKEND_PANDO
        self._client = PandoClient(conf)
        self._query_language = conf.query_language
        self._conc = FqsConcordanceService(self._client)
        self._texttypes = FqsTextTypesService(self._client)
        self._detail = FqsDetailService(self._client)
        self._freqs = FqsFreqService(self._client, self.get_corpus)
        self._colls = FqsCollService(self._client, self.get_corpus)
        self._subcorpora = FqsSubcorpusService(self._client)
        self._corp_info_cache: Dict[str, Tuple[float, PandoCorpusInfo, Optional[str]]] = {}

    @property
    def client(self) -> PandoClient:
        return self._client

    async def _fetch_label(self, corpname: str) -> Optional[str]:
        try:
            entry = await self._client.fqs_catalog_entry(corpname)
            return entry.get('label') if entry else None
        except Exception as ex:  # the label is not essential
            logging.getLogger(__name__).warning(f'Failed to get FQS catalogue entry of {corpname}: {ex}')
            return None

    async def get_corpus(
            self, corpname: str, no_cache_read: bool = False, subcorpus=None) -> FqsKCorpus:
        """
        Get a corpus (or a subcorpus) served by Pando.

        Args:
            corpname: a corpus ID
            no_cache_read: if True, corpus info is fetched from Pando even if cached
            subcorpus: an optional subcorpus - either an ID, a SubcorpusIdent or a SubcorpusRecord
        """
        corp = await self._get_whole_corpus(corpname, no_cache_read)
        if not subcorpus:
            return corp
        return await self._get_subcorpus(corp, subcorpus)

    @staticmethod
    async def _get_subcorpus(corp: FqsKCorpus, subcorpus) -> FqsKSubcorpus:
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
        definition = pando_definition(text_types=record.text_types, within=record.within_cond, cql=record.cql)
        if definition is None and not record.is_draft:
            raise UnsupportedBackendFeature(
                f'Subcorpus {record.id} has no stored definition so it cannot be used with the search backend "{corp.backend_id}"')
        return FqsKSubcorpus(corp, record, definition)

    async def _get_whole_corpus(self, corpname: str, no_cache_read: bool) -> FqsKCorpus:
        cached = self._corp_info_cache.get(corpname)
        if cached and not no_cache_read and time.time() - cached[0] < INFO_CACHE_TTL_SECS:
            _, info, label = cached
        else:
            info_ans, label = await asyncio.gather(
                self._client.get(corpname, '/info'), self._fetch_label(corpname))
            info = PandoCorpusInfo(info_ans)
            self._corp_info_cache[corpname] = (time.time(), info, label)
        return FqsKCorpus(
            corpname, info, conf_overrides={'NAME': label} if label else None, backend_id=self._ident,
            query_language=self._query_language)

    @property
    def ident(self) -> str:
        return self._ident

    @property
    def backend_type(self) -> str:
        return self._type

    @property
    def capabilities(self) -> BackendCapabilities:
        return self._capabilities

    @property
    def query_language(self) -> str:
        return self._query_language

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
        return _Unsupported('wordlist', self._ident)

    @property
    def keywords(self) -> KeywordsService:
        return _Unsupported('keywords', self._ident)
