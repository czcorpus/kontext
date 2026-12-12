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
        ...
        <fqs_url>http://localhost:8787</fqs_url>
        <fqs_jwt_secret>...</fqs_jwt_secret>
        <fqs_timeout_secs>60</fqs_timeout_secs>
        <pando_servers>   <!-- optional: corpora served directly by pando-server -->
            <item corpus="susanne">http://localhost:8765</item>
        </pando_servers>
    </search_backends>
"""

import asyncio
import logging
import time
from typing import Dict, Optional, Tuple

import settings

from ..abstract import (
    ALL_CONC_OPS, BACKEND_FQS, BackendCapabilities, CollService, ConcordanceService, DetailService, FreqService,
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

SETTINGS_SECTION = 'search_backends'


def load_client_conf() -> PandoClientConf:
    items = settings.get_full(SETTINGS_SECTION, 'pando_servers')
    pando_servers = {}
    if isinstance(items, list):  # list items => [(value, attributes), ...]
        for url, attrs in items:
            if url and attrs.get('corpus'):
                pando_servers[attrs['corpus']] = url.strip()
    return PandoClientConf(
        fqs_url=settings.get(SETTINGS_SECTION, 'fqs_url'),
        fqs_jwt_secret=settings.get(SETTINGS_SECTION, 'fqs_jwt_secret'),
        pando_servers=pando_servers,
        timeout_secs=float(settings.get(SETTINGS_SECTION, 'fqs_timeout_secs', 60) or 60))


class _Unsupported:
    """
    A placeholder for a service the backend does not provide (yet).
    Any access to the service's functions raises UnsupportedBackendFeature.
    """

    def __init__(self, name: str):
        self._name = name

    def __getattr__(self, item):
        raise UnsupportedBackendFeature(f'Function "{self._name}" is not supported by the search backend "fqs"')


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

    def __init__(self, conf: PandoClientConf):
        self._client = PandoClient(conf)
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
                'Subcorpora with aligned corpora are not supported by the search backend "fqs"')
        definition = pando_definition(text_types=record.text_types, within=record.within_cond, cql=record.cql)
        if definition is None and not record.is_draft:
            raise UnsupportedBackendFeature(
                f'Subcorpus {record.id} has no stored definition so it cannot be used with the search backend "fqs"')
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
        return FqsKCorpus(corpname, info, conf_overrides={'NAME': label} if label else None)

    @property
    def ident(self) -> str:
        return BACKEND_FQS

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
        return _Unsupported('wordlist')

    @property
    def keywords(self) -> KeywordsService:
        return _Unsupported('keywords')
