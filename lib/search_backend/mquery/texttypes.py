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
Text types (structural attribute values) and their sizes as provided by MQuery.

* values: GET /text-types-avail-values - values of all the SUBCORPATTRS attributes;
  attributes with more than AVAIL_VALUES_LIMIT values are omitted by MQuery
* "tokens" norm: GET /text-types-norms?attr=struct.attr
"""

import re
from typing import Dict, List

from ..abstract import StructNormsCalculator, TextTypesService
from .client import MQueryClient
from .corpus import MQueryKCorpus

AVAIL_VALUES_LIMIT = 100
"""max. number of values of an attribute returned by MQuery's /text-types-avail-values"""


class MQueryStructNormsCalc(StructNormsCalculator):
    """
    Sizes of structures with a specific attribute value. A whole distribution
    for an attribute is fetched once and then used for all its values.
    """

    def __init__(self, client: MQueryClient, corp: MQueryKCorpus, structname: str, subcnorm: str):
        self._client = client
        self._corp = corp
        self._structname = structname
        self._subcnorm = subcnorm
        self._data: Dict[str, Dict[str, int]] = {}

    async def _load(self, attrname: str) -> Dict[str, int]:
        if self._subcnorm == 'tokens':
            ans = await self._client.get(
                '/text-types-norms', self._corp.corpname, {'attr': f'{self._structname}.{attrname}'})
            return {k: int(v) for k, v in (ans.get('sizes') or {}).items()}
        return {}  # other norms (number of structures, numeric attributes) are not supported (yet)

    async def compute_norm(self, attrname: str, value: str) -> int:
        if attrname not in self._data:
            self._data[attrname] = await self._load(attrname)
        return self._data[attrname].get(value, 0)


class MQueryTextTypesService(TextTypesService):

    def __init__(self, client: MQueryClient):
        self._client = client

    async def _fetch_values(self, corp: MQueryKCorpus) -> Dict[str, List[str]]:
        ans = await self._client.get('/text-types-avail-values', corp.corpname)
        return {
            f'{item["struct"]}.{item["attr"]}': item.get('values') or []
            for item in ans.get('attributes') or []}

    async def values(self, corp, subcorpattrs, maxlistsize, shrink_list=(), collator_locale=None):
        from corplib import build_texttype_values
        names = [n for n in re.split(r'[,|]', subcorpattrs or '') if n not in ('', '#')]
        values = await self._fetch_values(corp) if names else {}

        def attr_size(name: str) -> int:
            # attributes omitted by MQuery have too many values to be presented as lists
            return len(values[name]) if name in values else max(maxlistsize, AVAIL_VALUES_LIMIT) + 1

        return build_texttype_values(
            corp, subcorpattrs, maxlistsize, shrink_list, collator_locale,
            attr_size=attr_size,
            attr_values=lambda n: values.get(n, []))

    def norms_calc(self, corp, structname, subcnorm):
        return MQueryStructNormsCalc(self._client, corp, structname, subcnorm)
