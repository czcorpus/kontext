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
from typing import Optional

from corplib.abstract import AbstractKCorpus


class AbstractConcordance(ABC):
    """
    AbstractConcordance is an engine-independent view of a calculated
    (or being calculated) concordance as used by KonText's action models
    and views.

    Engine-specific operations (KWIC lines, sorting indices, alignment
    switching, frequency distributions, ...) are still provided by concrete
    implementations and are being gradually moved behind the search backend
    layer (see lib/search_backend).
    """

    @property
    @abstractmethod
    def orig_corp(self) -> AbstractKCorpus:
        """
        The corpus the concordance has been created for (in case of aligned
        corpora, this is the primary corpus even if the concordance has been
        switched to an aligned one).
        """
        pass

    @abstractmethod
    def size(self) -> int:
        pass

    @abstractmethod
    def fullsize(self) -> int:
        pass

    @abstractmethod
    def finished(self) -> bool:
        pass

    @abstractmethod
    def compute_ARF(self) -> float:
        pass

    @abstractmethod
    def get_conc_file(self) -> Optional[str]:
        """
        Return a path of a cache file the concordance has been loaded from
        (if applicable to the respective engine).
        """
        pass

    def switch_aligned(self, corpname: str):
        """
        Make an aligned corpus (or the original one) the current one
        (for engines supporting aligned corpora).
        """
        pass

    @property
    def is_initial(self) -> bool:
        """
        Return True if the concordance is just a placeholder for a result
        which is still being calculated (i.e. there are no rows available yet).
        """
        return False
