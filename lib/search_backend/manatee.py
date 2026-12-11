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

from .abstract import BACKEND_MANATEE, BackendCapabilities, SearchBackend


class ManateeBackend(SearchBackend):
    """
    The default search backend based on the Manatee library.
    Supports all the KonText features.
    """

    _capabilities = BackendCapabilities()

    @property
    def ident(self) -> str:
        return BACKEND_MANATEE

    @property
    def capabilities(self) -> BackendCapabilities:
        return self._capabilities
