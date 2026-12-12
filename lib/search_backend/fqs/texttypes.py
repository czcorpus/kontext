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
Text types (structural attribute values) and their sizes as provided by Pando.

* values of a structural attribute: a program `show values <struct>_<attr>`
  (each value with the number of structures having the value = "freq" norm;
  FQS does not offer pando-server's equivalent GET /values/<attr>)
* "tokens" norm: a program `A = []; count A by <struct>_<attr>`
"""

import re
from typing import Dict, List

from ..abstract import StructNormsCalculator, TextTypesService
from .client import PandoClient
from .corpus import FqsKCorpus

MAX_VALUES = 10_000_000


def pando_structattr(name: str) -> str:
    """doc.id => doc_id"""
    return name.replace('.', '_')


async def show_values(client: PandoClient, corpname: str, pando_attr: str, limit: int):
    return await client.post(corpname, '/run', {'cql': f'show values {pando_attr}', 'group_limit': limit})


class FqsStructNormsCalc(StructNormsCalculator):
    """
    Sizes of structures with a specific attribute value. A whole distribution
    for an attribute is fetched once and then used for all its values.
    """

    def __init__(self, client: PandoClient, corp: FqsKCorpus, structname: str, subcnorm: str):
        self._client = client
        self._corp = corp
        self._structname = structname
        self._subcnorm = subcnorm
        self._data: Dict[str, Dict[str, int]] = {}

    async def _load(self, attrname: str) -> Dict[str, int]:
        pattr = pando_structattr(f'{self._structname}.{attrname}')
        if self._subcnorm == 'freq':
            ans = await show_values(self._client, self._corp.corpname, pattr, MAX_VALUES)
            return {v['value']: int(v['count']) for v in ans.get('values', [])}
        elif self._subcnorm == 'tokens':
            body = {'cql': f'A = []; count A by {pattr}', 'limit': MAX_VALUES, 'group_limit': MAX_VALUES}
            if self._corp.pando_subcorpus:
                body['subcorpus'] = self._corp.pando_subcorpus
            ans = await self._client.post(self._corp.corpname, '/run', body)
            return {row['key']: int(row['count']) for row in ans.get('rows', [])}
        return {}  # other norms (numeric attributes, e.g. 'wordcount') are not supported (yet)

    async def compute_norm(self, attrname: str, value: str) -> int:
        if attrname not in self._data:
            self._data[attrname] = await self._load(attrname)
        return self._data[attrname].get(value, 0)


class FqsTextTypesService(TextTypesService):

    def __init__(self, client: PandoClient):
        self._client = client

    async def _fetch_values(self, corp: FqsKCorpus, name: str, limit: int) -> List[str]:
        ans = await show_values(self._client, corp.corpname, pando_structattr(name), limit)
        return [v['value'] for v in ans.get('values', [])]

    async def values(self, corp, subcorpattrs, maxlistsize, shrink_list=(), collator_locale=None):
        from corplib import build_texttype_values
        sizes = corp.pando_info.structattr_sizes
        values: Dict[str, List[str]] = {}
        # fetch lists of values only for attributes presented as lists (see build_texttype_values)
        for name in re.split(r'[,|]', subcorpattrs or ''):
            if name in ('', '#') or name in (shrink_list or ()):
                continue
            if corp.get_conf(f'{name}.TEXTBOXLENGTH') and not corp.get_conf(f'{name}.HIERARCHICAL'):
                continue
            size = sizes.get(name, 0)
            if size <= maxlistsize or corp.get_conf(f'{name}.HIERARCHICAL'):
                values[name] = await self._fetch_values(corp, name, max(size, 1))
        return build_texttype_values(
            corp, subcorpattrs, maxlistsize, shrink_list, collator_locale,
            attr_size=lambda n: sizes.get(n, 0),
            attr_values=lambda n: values.get(n, []))

    def norms_calc(self, corp, structname, subcnorm):
        return FqsStructNormsCalc(self._client, corp, structname, subcnorm)
