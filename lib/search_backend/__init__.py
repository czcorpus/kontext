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
The search backend layer sits between KonText's actions and the actual
search engines. Each corpus is served by exactly one backend instance.

Backend instances are defined in the main configuration (how to reach
an engine, credentials, timeouts):

    <search_backends>
        <default>legacy</default>   <!-- an instance serving corpora without explicit assignment -->
        <backends>
            <item id="legacy" type="manatee" />
            <item id="pando" type="fqs" url="http://localhost:8787" jwt_secret="..." timeout_secs="60" />
            <item id="pando-dev" type="pando" url="http://localhost:8765" />
        </backends>
    </search_backends>

Supported types:

* manatee - the "classic" NoSketchEngine Manatee (in-process library); at most one instance
* fqs - the Pando engine reached via the FQS HTTP server
* pando - a single pando-server (without FQS); mostly for development
* mquery - the MQuery server (https://github.com/czcorpus/mquery)

With no such section, there is an implicit instance "manatee" (of the type manatee)
serving all the corpora.

The assignment of corpora to backend instances is a corpus property stored
by the corparch plug-in (see AbstractCorporaArchive.get_search_backend()).
Corpora without an assignment are served by the default instance.
"""

import logging
import time
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Dict, Optional, Tuple

import settings

from .abstract import (
    BACKEND_FQS, BACKEND_MANATEE, BACKEND_MQUERY, BACKEND_PANDO, QUERY_LANG_MANATEE, QUERY_LANG_PANDO, BackendCapabilities,
    ConcCalcStatus, ConcordanceService, IncompatibleBackendsError, SearchBackend, UnsupportedBackendFeature)

if TYPE_CHECKING:
    from corplib.abstract import AbstractKCorpus

SETTINGS_SECTION = 'search_backends'

DEFAULT_MANATEE_ID = 'manatee'

ASSIGNMENT_CACHE_TTL_SECS = 60


@dataclass
class BackendInstanceConf:
    ident: str
    type: str
    params: Dict[str, str] = field(default_factory=dict)


def _load_instances() -> Dict[str, BackendInstanceConf]:
    ans: Dict[str, BackendInstanceConf] = {}
    items = settings.get_full(SETTINGS_SECTION, 'backends')
    if isinstance(items, list):  # list items => [(value, attributes), ...]
        for _, attrs in items:
            attrs = dict(attrs)
            ident = attrs.pop('id', None)
            btype = attrs.pop('type', None)
            if not ident or not btype:
                raise ValueError(f'Invalid search backend definition (missing id or type): {attrs}')
            if btype not in (BACKEND_MANATEE, BACKEND_FQS, BACKEND_PANDO, BACKEND_MQUERY):
                raise ValueError(f'Unknown search backend type "{btype}" (instance "{ident}")')
            if ident in ans:
                raise ValueError(f'Duplicate search backend instance "{ident}"')
            ans[ident] = BackendInstanceConf(ident=ident, type=btype, params=attrs)
    manatee_ids = [k for k, v in ans.items() if v.type == BACKEND_MANATEE]
    if len(manatee_ids) > 1:
        raise ValueError(f'Only one search backend of the type manatee is allowed (found: {", ".join(manatee_ids)})')
    if not manatee_ids:
        ans[DEFAULT_MANATEE_ID] = BackendInstanceConf(ident=DEFAULT_MANATEE_ID, type=BACKEND_MANATEE)
    return ans


_instances: Optional[Dict[str, BackendInstanceConf]] = None

_backends: Dict[str, SearchBackend] = {}

_assignments: Dict[str, Tuple[float, Optional[str]]] = {}


def _get_instances() -> Dict[str, BackendInstanceConf]:
    global _instances
    if _instances is None:
        _instances = _load_instances()
    return _instances


def reset():
    """
    Forget loaded configuration, created backends and cached corpus assignments
    (mostly for testing).
    """
    global _instances
    _instances = None
    _backends.clear()
    _assignments.clear()


def manatee_backend_id() -> str:
    for ident, conf in _get_instances().items():
        if conf.type == BACKEND_MANATEE:
            return ident
    return DEFAULT_MANATEE_ID


def default_backend_id() -> str:
    return settings.get(SETTINGS_SECTION, 'default', None) or manatee_backend_id()


def backend_type(backend_id: str) -> str:
    try:
        return _get_instances()[backend_id].type
    except KeyError:
        raise UnsupportedBackendFeature(f'Search backend "{backend_id}" is not configured')


async def _corparch_assignment(corpus_id: str) -> Optional[str]:
    import plugins  # imported lazily to prevent circular imports
    if not plugins.runtime.CORPARCH.exists:
        return None
    cached = _assignments.get(corpus_id)
    if cached and time.time() - cached[0] < ASSIGNMENT_CACHE_TTL_SECS:
        return cached[1]
    try:
        with plugins.runtime.CORPARCH as ca:
            ans = await ca.get_search_backend(corpus_id)
    except Exception as ex:
        logging.getLogger(__name__).error(f'Failed to get search backend of corpus {corpus_id}: {ex}')
        if cached:
            return cached[1]
        raise
    _assignments[corpus_id] = (time.time(), ans)
    return ans


async def backend_id_for_corpus(corpus_id: str) -> str:
    """
    Resolve an ID of a backend instance serving a corpus. For subcorpora, the parent
    corpus ID is expected.
    """
    return (await _corparch_assignment(corpus_id)) or default_backend_id()


def get_backend(backend_id: str) -> SearchBackend:
    backend = _backends.get(backend_id)
    if backend is not None:
        return backend
    conf = _get_instances().get(backend_id)
    if conf is None:
        raise UnsupportedBackendFeature(f'Search backend "{backend_id}" is not configured')
    if conf.type == BACKEND_MANATEE:
        from .manatee import ManateeBackend
        backend = ManateeBackend(conf.ident)
    elif conf.type == BACKEND_MQUERY:
        from .mquery import MQueryBackend
        from .mquery import client_conf_from_params as mquery_client_conf
        backend = MQueryBackend(conf.ident, mquery_client_conf(conf.ident, conf.params))
    else:
        # imported lazily: the backend imports modules depending on this package
        from .fqs import FqsBackend, client_conf_from_params
        backend = FqsBackend(conf.ident, client_conf_from_params(conf.ident, conf.type, conf.params))
    _backends[backend_id] = backend
    return backend


async def backend_for_corpus(corpus_id: str) -> SearchBackend:
    return get_backend(await backend_id_for_corpus(corpus_id))


def backend_of(corp: 'AbstractKCorpus') -> SearchBackend:
    """
    Return the search backend serving a corpus instance
    """
    return get_backend(corp.backend_id)


async def require_same_backend(*corpus_ids: str) -> str:
    """
    Make sure all the corpora are served by the same backend (e.g. aligned corpora,
    a corpus and its reference corpus in keywords,...).
    Return the ID of the common backend.
    """
    found = {await backend_id_for_corpus(c) for c in corpus_ids if c}
    if len(found) > 1:
        raise IncompatibleBackendsError(
            f'Corpora {", ".join(c for c in corpus_ids if c)} are served by different search backends '
            f'({", ".join(sorted(found))})')
    return found.pop() if found else default_backend_id()


__all__ = [
    'BACKEND_FQS', 'BACKEND_MANATEE', 'BACKEND_MQUERY', 'BACKEND_PANDO', 'QUERY_LANG_MANATEE', 'QUERY_LANG_PANDO',
    'BackendCapabilities', 'ConcCalcStatus',
    'ConcordanceService', 'IncompatibleBackendsError', 'SearchBackend', 'UnsupportedBackendFeature',
    'backend_for_corpus', 'backend_of', 'backend_id_for_corpus', 'backend_type', 'default_backend_id',
    'get_backend', 'manatee_backend_id', 'require_same_backend', 'reset',
]
