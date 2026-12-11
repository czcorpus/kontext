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
search engines. Each corpus is served by exactly one backend:

* manatee - the "classic" NoSketchEngine Manatee (in-process library)
* fqs - the Pando engine reached via the FQS HTTP server

The backend of a corpus is resolved from the <search_backends> section
of the main configuration:

    <search_backends>
        <default>manatee</default>          <!-- manatee | fqs -->
        <fqs_corpora>                       <!-- exceptions to the default -->
            <item>syn2020</item>
        </fqs_corpora>
        <manatee_corpora>
            <item>intercorp_v16_en</item>
        </manatee_corpora>
        <fqs_url>http://localhost:8095</fqs_url>
        <fqs_jwt_secret>...</fqs_jwt_secret>
        <fqs_timeout_secs>60</fqs_timeout_secs>
        <pando_servers>                     <!-- corpora served directly by a pando-server -->
            <item corpus="susanne">http://localhost:8765</item>
        </pando_servers>
    </search_backends>

With no such section, all corpora are served by Manatee. A per-installation
setup is just a special case where only <default> is used.

The configuration (and not the corparch plug-in) is the source of truth
because corpora must be instantiated also in worker processes (where no
plug-in context is available) and because corparch itself depends on
CorpusFactory to fetch low-level corpus info.
"""

from typing import TYPE_CHECKING, Dict

import settings

from .abstract import (
    BACKEND_FQS, BACKEND_MANATEE, BackendCapabilities, ConcCalcStatus, ConcordanceService,
    IncompatibleBackendsError, SearchBackend, UnsupportedBackendFeature)
from .manatee import ManateeBackend

if TYPE_CHECKING:
    from corplib.abstract import AbstractKCorpus

SETTINGS_SECTION = 'search_backends'

_backends: Dict[str, SearchBackend] = {
    BACKEND_MANATEE: ManateeBackend(),
}


def default_backend_id() -> str:
    return settings.get(SETTINGS_SECTION, 'default', BACKEND_MANATEE) or BACKEND_MANATEE


def backend_id_for_corpus(corpus_id: str) -> str:
    """
    Resolve an ID of a backend serving a corpus. For subcorpora, the parent
    corpus ID is expected.
    """
    default = default_backend_id()
    for backend_id in (BACKEND_MANATEE, BACKEND_FQS):
        if backend_id != default and corpus_id in settings.get_list(SETTINGS_SECTION, f'{backend_id}_corpora'):
            return backend_id
    return default


def get_backend(backend_id: str) -> SearchBackend:
    if backend_id == BACKEND_FQS and BACKEND_FQS not in _backends:
        # created lazily: the backend needs a loaded configuration and it imports
        # modules depending on this package
        from .fqs import FqsBackend, load_client_conf
        _backends[BACKEND_FQS] = FqsBackend(load_client_conf())
    try:
        return _backends[backend_id]
    except KeyError:
        raise UnsupportedBackendFeature(f'Search backend "{backend_id}" is not available')


def backend_for_corpus(corpus_id: str) -> SearchBackend:
    return get_backend(backend_id_for_corpus(corpus_id))


def backend_of(corp: 'AbstractKCorpus') -> SearchBackend:
    """
    Return the search backend serving a corpus instance
    """
    return get_backend(corp.backend_id)


def require_same_backend(*corpus_ids: str) -> str:
    """
    Make sure all the corpora are served by the same backend (e.g. aligned corpora,
    a corpus and its reference corpus in keywords,...).
    Return the ID of the common backend.
    """
    found = {backend_id_for_corpus(c) for c in corpus_ids if c}
    if len(found) > 1:
        raise IncompatibleBackendsError(
            f'Corpora {", ".join(corpus_ids)} are served by different search backends ({", ".join(sorted(found))})')
    return found.pop() if found else default_backend_id()


__all__ = [
    'BACKEND_FQS', 'BACKEND_MANATEE', 'BackendCapabilities', 'ConcCalcStatus', 'ConcordanceService',
    'IncompatibleBackendsError', 'SearchBackend', 'UnsupportedBackendFeature', 'backend_for_corpus', 'backend_of',
    'backend_id_for_corpus', 'default_backend_id', 'get_backend', 'require_same_backend',
]
