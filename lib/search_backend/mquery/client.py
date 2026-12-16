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
An HTTP client of the MQuery server (https://github.com/czcorpus/mquery).
"""

import asyncio
import json
import logging
from dataclasses import dataclass
from typing import Any, Dict, Optional

import aiohttp
from action.errors import UserReadableException
from conclib.errors import ConcordanceQuerySyntaxError

CONC_CACHE_HEADER = 'MQuery-Conc-Cache'

SUBC_AUX_DATA_ERROR_CODE = 'subcAuxDataError'
"""An error code used by MQuery in case a preparation of subcorpus auxiliary data failed"""


class MQueryError(Exception):
    """
    An error reported by MQuery
    """

    def __init__(self, message: str, status: int = 500, payload: Optional[Dict[str, Any]] = None):
        super().__init__(message)
        self.status = status
        self.payload = payload or {}

    @property
    def op_index(self) -> Optional[int]:
        """
        An index of the concordance operation which failed (if reported)
        """
        return self.payload.get('opIndex')


class MQueryQueryError(MQueryError, ConcordanceQuerySyntaxError):
    """
    A user-caused error (a query syntax error, an invalid operation); views report
    it to the user as any other query syntax error
    """
    pass


class MQuerySubcAuxDataError(MQueryError, UserReadableException):
    """
    MQuery failed to prepare auxiliary data of a subcorpus. Some calculations require
    such data (e.g. sizes of text types within the subcorpus in case of text types
    frequencies) and MQuery creates them on demand - i.e. there is no need
    to trigger the calculation from KonText.
    """

    def __init__(self, message: str, status: int = 500, payload: Optional[Dict[str, Any]] = None):
        super().__init__(message, status, payload)
        self.code = status  # (UserReadableException uses 400 by default)


@dataclass
class MQueryClientConf:
    url: str
    timeout_secs: float = 60
    conc_cache_ttl: Optional[str] = None
    """If set (e.g. '10m'), MQuery is asked to store calculated concordances (see the MQuery-Conc-Cache header)"""


class MQueryClient:

    def __init__(self, conf: MQueryClientConf):
        self._conf = conf
        self._sessions: Dict[int, aiohttp.ClientSession] = {}

    @property
    def conf(self) -> MQueryClientConf:
        return self._conf

    def _http_session(self) -> aiohttp.ClientSession:
        # aiohttp sessions are bound to an event loop (Sanic workers, tests may use different loops)
        loop_id = id(asyncio.get_running_loop())
        sess = self._sessions.get(loop_id)
        if sess is None or sess.closed:
            sess = aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=self._conf.timeout_secs))
            self._sessions[loop_id] = sess
        return sess

    def _url(self, path: str, corpus_id: str, *extra: str) -> str:
        return '/'.join([self._conf.url.rstrip('/'), path.strip('/'), corpus_id, *extra])

    def _headers(self) -> Dict[str, str]:
        headers = {'Content-Type': 'application/json'}
        if self._conf.conc_cache_ttl:
            headers[CONC_CACHE_HEADER] = self._conf.conc_cache_ttl
        return headers

    @staticmethod
    async def _process(resp: aiohttp.ClientResponse) -> Dict[str, Any]:
        text = await resp.text()
        try:
            payload = json.loads(text)
        except ValueError:
            payload = None
        if resp.status >= 400:
            payload = payload if isinstance(payload, dict) else {}
            msg = payload.get('error') or text
            if payload.get('code') == SUBC_AUX_DATA_ERROR_CODE:
                # (user-readable errors are not logged by the action controller)
                logging.getLogger(__name__).error(f'MQuery error ({resp.status}) at {resp.url}: {msg}')
                raise MQuerySubcAuxDataError(
                    'Failed to prepare subcorpus data required by the calculation. Please try again later.',
                    resp.status, payload)
            if resp.status in (400, 422) or payload.get('opIndex') is not None:
                raise MQueryQueryError(str(msg), resp.status, payload)
            raise MQueryError(f'MQuery error ({resp.status}): {msg}', resp.status, payload)
        if not isinstance(payload, dict):
            raise MQueryError(f'Invalid MQuery response: {text[:200]}', resp.status)
        if payload.get('error'):
            raise MQueryError(f'MQuery error: {payload["error"]}', resp.status, payload)
        return payload

    async def get(self, path: str, corpus_id: str, params: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        async with self._http_session().get(
                self._url(path, corpus_id), params={k: str(v) for k, v in (params or {}).items()},
                headers=self._headers()) as resp:
            return await self._process(resp)

    async def post(self, path: str, corpus_id: str, body: Dict[str, Any]) -> Dict[str, Any]:
        async with self._http_session().post(
                self._url(path, corpus_id), json=body, headers=self._headers()) as resp:
            return await self._process(resp)

    async def post_item(
            self, path: str, corpus_id: str, item_id: str, body: Dict[str, Any]) -> Dict[str, Any]:
        """
        POST to a resource identified by a corpus and an item, e.g. /tools/subcorpus/{corpus}/{item}
        """
        async with self._http_session().post(
                self._url(path, corpus_id, item_id), json=body, headers=self._headers()) as resp:
            return await self._process(resp)

    async def delete_item(self, path: str, corpus_id: str, item_id: str) -> Dict[str, Any]:
        async with self._http_session().delete(
                self._url(path, corpus_id, item_id), headers=self._headers()) as resp:
            return await self._process(resp)

    async def close(self):
        for sess in self._sessions.values():
            if not sess.closed:
                await sess.close()
        self._sessions = {}
