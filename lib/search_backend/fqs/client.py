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
An HTTP client of the Pando search engine.

KonText speaks Pando's own server API (pando-server routes /query, /run,
/info, /status, /context, /session). The API is reachable either via
the FQS server (which serves many corpora, adds access control and limits
and expects a "corpus" argument in each request) or directly via
a pando-server instance serving a single corpus (useful for development
and simple installations).
"""

import asyncio
import base64
import hashlib
import hmac
import json
import logging
import time
from dataclasses import dataclass, field
from typing import Any, Dict, Optional

import aiohttp
from conclib.errors import ConcordanceQuerySyntaxError

from ..abstract import UnsupportedBackendFeature


class PandoError(Exception):
    """
    An error reported by Pando (or FQS)
    """

    def __init__(self, message: str, status: int = 500, payload: Optional[Dict[str, Any]] = None):
        super().__init__(message)
        self.status = status
        self.payload = payload or {}


class PandoQueryError(PandoError, ConcordanceQuerySyntaxError):
    """
    A user-caused error (typically a query syntax error); views report it
    to the user as any other query syntax error
    """
    pass


class PandoUnknownSession(PandoError):
    pass


_FQS_QUERY_ARGS = {'dialect': 'language', 'offset': 'start', 'limit': 'size'}
"""pando-server /query argument => FQS /query argument"""


def _b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b'=').decode('ascii')


def make_jwt(secret: str, claims: Dict[str, Any]) -> str:
    """
    Create an HS256 JSON Web Token as accepted by FQS (--jwt-secret)
    """
    header = _b64url(json.dumps({'alg': 'HS256', 'typ': 'JWT'}, separators=(',', ':')).encode())
    payload = _b64url(json.dumps(claims, separators=(',', ':')).encode())
    signing_input = f'{header}.{payload}'.encode('ascii')
    sig = hmac.new(secret.encode('utf-8'), signing_input, hashlib.sha256).digest()
    return f'{header}.{payload}.{_b64url(sig)}'


@dataclass
class PandoClientConf:
    fqs_url: Optional[str] = None
    """Base URL of an FQS server"""

    fqs_jwt_secret: Optional[str] = None

    pando_servers: Dict[str, str] = field(default_factory=dict)
    """corpus ID => base URL of a pando-server serving (only) the corpus; takes precedence over FQS"""

    timeout_secs: float = 60

    jwt_role: str = 'user'

    jwt_ttl_secs: int = 300


class PandoClient:
    """
    PandoClient sends requests to Pando's server API (via FQS or directly to a pando-server)
    and unwraps answers. All the methods return the "result" part of a Pando answer.
    """

    def __init__(self, conf: PandoClientConf):
        self._conf = conf
        self._sessions: Dict[int, aiohttp.ClientSession] = {}

    def _http_session(self) -> aiohttp.ClientSession:
        # aiohttp sessions are bound to an event loop (Sanic workers, tests may use different loops)
        loop_id = id(asyncio.get_running_loop())
        sess = self._sessions.get(loop_id)
        if sess is None or sess.closed:
            sess = aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=self._conf.timeout_secs))
            self._sessions[loop_id] = sess
        return sess

    def _target(self, corpus_id: str) -> (str, bool):
        """
        returns: base URL, flag whether the target is FQS
        """
        if corpus_id in self._conf.pando_servers:
            return self._conf.pando_servers[corpus_id].rstrip('/'), False
        if self._conf.fqs_url:
            return self._conf.fqs_url.rstrip('/'), True
        raise UnsupportedBackendFeature(f'No Pando server configured for corpus {corpus_id}')

    def _headers(self, user_id: Optional[int]) -> Dict[str, str]:
        headers = {'Content-Type': 'application/json'}
        if self._conf.fqs_jwt_secret:
            claims = {'role': self._conf.jwt_role, 'exp': int(time.time()) + self._conf.jwt_ttl_secs}
            if user_id is not None:
                claims['user'] = str(user_id)
            headers['Authorization'] = f'Bearer {make_jwt(self._conf.fqs_jwt_secret, claims)}'
        return headers

    @staticmethod
    def _raise_error(status: int, payload: Any, text: str):
        payload = payload if isinstance(payload, dict) else {}
        msg = payload.get('error') or (payload.get('result') or {}).get('error') or text
        if payload.get('unknown_session'):
            raise PandoUnknownSession(str(msg), status, payload)
        if status == 400:  # Pando: a syntax error, an invalid program etc.
            raise PandoQueryError(str(msg), status, payload)
        raise PandoError(f'Pando error ({status}): {msg}', status, payload)

    async def _process(self, resp: aiohttp.ClientResponse, full_answer: bool = False) -> Dict[str, Any]:
        text = await resp.text()
        try:
            payload = json.loads(text)
        except ValueError:
            payload = None
        if resp.status >= 400:
            self._raise_error(resp.status, payload, text)
        if not isinstance(payload, dict):
            raise PandoError(f'Invalid Pando response: {text[:200]}', resp.status)
        if payload.get('ok') is False:
            self._raise_error(400, payload, text)
        result = payload.get('result', payload)
        if isinstance(result, dict) and result.get('error'):
            self._raise_error(400, result, text)
        return payload if full_answer else result

    @staticmethod
    def _fqs_query_body(body: Dict[str, Any]) -> Dict[str, Any]:
        """
        FQS's /query is its own (engine-neutral) route: it names some of pando-server's
        arguments differently (other routes like /run are passed to Pando as they are)
        """
        ans = dict(body)
        for pando_name, fqs_name in _FQS_QUERY_ARGS.items():
            if pando_name in ans:
                ans[fqs_name] = ans.pop(pando_name)
        return ans

    @staticmethod
    def _unwrap_fqs_query(ans: Dict[str, Any]) -> Dict[str, Any]:
        """
        FQS wraps the engine's /query answer: {..., raw: {done: {result: {...}, errors: [...]}}}
        """
        done = (ans.get('raw') or {}).get('done')
        if not isinstance(done, dict):
            return ans
        if done.get('errors'):
            err = done['errors'][0]
            msg = err.get('message', err) if isinstance(err, dict) else err
            raise PandoQueryError(str(msg), 400, done)
        return done.get('result', {})

    async def post(
            self, corpus_id: str, path: str, body: Dict[str, Any], user_id: Optional[int] = None,
            full_answer: bool = False) -> Dict[str, Any]:
        """
        Send a request to Pando (via FQS or directly to a pando-server). Normally,
        the "result" part of the answer is returned. With full_answer=True, the whole
        answer (incl. e.g. the "subcorpus" info) is returned (not available for FQS's /query).
        """
        base, is_fqs = self._target(corpus_id)
        fqs_query = is_fqs and path == '/query'
        full_answer = full_answer and not fqs_query
        if is_fqs:
            body = dict(body, corpus=corpus_id)
            if fqs_query:
                body = self._fqs_query_body(body)
        t0 = time.time()
        async with self._http_session().post(
                f'{base}{path}', data=json.dumps(body), headers=self._headers(user_id)) as resp:
            ans = await self._process(resp, full_answer)
        if fqs_query:
            ans = self._unwrap_fqs_query(ans)
        logging.getLogger(__name__).debug(
            'Pando POST %s (%s) took %01.3fs', path, corpus_id, time.time() - t0)
        return ans

    async def get(
            self, corpus_id: str, path: str, params: Optional[Dict[str, Any]] = None,
            user_id: Optional[int] = None) -> Dict[str, Any]:
        base, is_fqs = self._target(corpus_id)
        params = dict(params or {})
        if is_fqs:
            params['corpus'] = corpus_id
        async with self._http_session().get(
                f'{base}{path}', params={k: str(v) for k, v in params.items()},
                headers=self._headers(user_id)) as resp:
            return await self._process(resp)

    async def fqs_catalog_entry(self, corpus_id: str) -> Optional[Dict[str, Any]]:
        """
        Get the FQS catalogue entry of a corpus (label, languages, ...). For corpora
        served directly by a pando-server, None is returned.
        """
        base, is_fqs = self._target(corpus_id)
        if not is_fqs:
            return None
        async with self._http_session().get(
                f'{base}/corpora', params={'q': corpus_id}, headers=self._headers(None)) as resp:
            ans = await self._process(resp)
        for item in ans.get('corpora', []):
            if item.get('id') == corpus_id:
                return item
        return None

    async def close(self):
        for sess in self._sessions.values():
            if not sess.closed:
                await sess.close()
        self._sessions = {}
