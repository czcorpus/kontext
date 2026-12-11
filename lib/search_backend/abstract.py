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

from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import FrozenSet

from action.errors import UserReadableException
from dataclasses_json import dataclass_json

BACKEND_MANATEE = 'manatee'
BACKEND_FQS = 'fqs'


class UnsupportedBackendFeature(UserReadableException):
    """
    Raised when an action requires a feature the respective
    search backend does not provide.
    """

    def __init__(self, message: str):
        super().__init__(message, code=422)


class IncompatibleBackendsError(UserReadableException):
    """
    Raised when an action combines corpora served by different
    search backends (aligned corpora, reference corpus,...).
    """

    def __init__(self, message: str):
        super().__init__(message, code=422)


# concordance operation codes as used in KonText's query chain ("q" argument);
# the first character of an operation item
ALL_CONC_OPS = frozenset('qaspnPNrfDFxXdgat')


@dataclass_json
@dataclass(frozen=True)
class BackendCapabilities:
    """
    Describes which KonText features a search backend supports.
    The information is also passed to the client so it can hide/disable
    respective UI components.
    """
    conc_ops: FrozenSet[str] = ALL_CONC_OPS
    aligned_corpora: bool = True
    freqs: bool = True
    collocations: bool = True
    coll_measures: str = 'tm3lspdrf'
    """
    Manatee-style codes of supported collocation measures
    (t: T-score, m: MI, 3: MI3, l: log likelihood, s: min. sensitivity,
    p: MI.log_f, d: logDice, r: rel. freq., f: abs. freq.)
    """
    dispersion: bool = True
    wordlist: bool = True
    keywords: bool = True
    pquery: bool = True
    subcorpora: bool = True
    line_groups: bool = True

    def supports_conc_op(self, op: str) -> bool:
        return op[:1] in self.conc_ops

    def to_client(self):
        ans = self.to_dict()
        ans['conc_ops'] = sorted(self.conc_ops)
        return ans


class SearchBackend(ABC):
    """
    SearchBackend represents a search engine serving one or more corpora.

    It is being gradually populated with engine-specific services
    (concordance calculation, frequencies, collocations,...) which
    are currently called directly by KonText's actions.
    """

    @property
    @abstractmethod
    def ident(self) -> str:
        pass

    @property
    @abstractmethod
    def capabilities(self) -> BackendCapabilities:
        pass

    def require(self, feature: str):
        """
        Raise UnsupportedBackendFeature in case the backend does not
        support a feature (= a boolean attribute of BackendCapabilities)
        """
        if not getattr(self.capabilities, feature, False):
            raise UnsupportedBackendFeature(
                f'Function "{feature}" is not supported by the search backend "{self.ident}"')

    def export_client_conf(self):
        return dict(ident=self.ident, capabilities=self.capabilities.to_client())
