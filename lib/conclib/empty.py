# Copyright (c) 2020 Charles University, Faculty of Arts,
#                    Department of Linguisticss
# Copyright (c) 2020 Tomas Machalek <tomas.machalek@gmail.com>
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

from typing import Optional

from conclib.abstract import AbstractConcordance
from corplib.corpus import AbstractKCorpus


class InitialConc(AbstractConcordance):
    """
    InitialConc represents a concordance which has always zero rows,
    but it is also expected to be calculated further. It is used by KonText
    as an initial replacement for the manatee.Concordance
    in case it is reasonable to expect the actual calculation to take a long time
    before any (initial few rows) data arrive.
    """

    def __init__(
            self,
            corp: AbstractKCorpus,
            cache_path: Optional[str] = None,
            finished: bool = False,
            handle_as_slow_query: bool = False):
        self._corp = corp
        self._cache_path = cache_path
        self._finished = finished
        self._handle_as_slow_query = handle_as_slow_query

    def corp(self):
        return self._corp

    @property
    def handle_as_slow_query(self):
        return self._handle_as_slow_query

    @property
    def orig_corp(self):
        return self._corp

    def get_conc_file(self):
        return self._cache_path

    def size(self) -> int:
        return 0

    def fullsize(self) -> int:
        return 0

    def switch_aligned(self, *args, **kw):
        pass

    def add_aligned(self, *args, **kw):
        pass

    def get_aligned(self, corps_with_colls):
        pass

    def set_linegroup_at_pos(self, *args, **kw):
        pass

    def linegroup_sort(self, *args, **kw):
        pass

    def compute_ARF(self):
        return 0

    def finished(self):
        return self._finished

    @property
    def is_initial(self) -> bool:
        return True
