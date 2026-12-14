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
Details of individual corpus positions as provided by MQuery:

* a wider context of a hit and a full reference - MQuery's /corp-regions provides
  raw contents of corpus regions (Manatee's CorpRegion) and values of attributes
  at a position, so the same (engine independent) code as for Manatee is used
  (kwiclib.detail);
* values of an attribute of structures matching another attribute - a frequency
  distribution of a concordance `<struct attr="val">[]` by `struct.search_attr`
"""

import asyncio
from typing import Any, Dict, List, Sequence

import settings
from kwiclib.common import tokens2strclass
from kwiclib.detail import build_detail_context, detail_context_spec, full_ref_attrs, full_ref_data

from ..abstract import DetailService
from .client import MQueryClient, MQueryQueryError
from .conc import MQueryConcordanceService
from .corpus import MQueryKCorpus

MAX_REGION_SIZE = 10000
"""max. size of a region accepted by MQuery"""

MATCHING_STRUCTATTR_LIMIT = 1_000_000


def _cql_str(value: str) -> str:
    return value.replace('\\', '\\\\').replace('"', '\\"')


def _split_list(v: str) -> List[str]:
    return [x for x in v.split(',') if x]


class MQueryDetailService(DetailService):

    def __init__(self, client: MQueryClient):
        self._client = client

    async def _regions(
            self, corp: MQueryKCorpus, attrs: str, structs: str, regions: Sequence[Sequence[int]],
            refs: Sequence[str] = (), refs_pos: int = 0) -> Dict[str, Any]:
        return await self._client.post(
            '/corp-regions', corp.corpname,
            dict(attrs=_split_list(attrs), structs=_split_list(structs), regions=[list(r) for r in regions],
                 refs=list(refs), refsPos=refs_pos))

    async def detail_context(
            self, corp, pos, hitlen=1, detail_left_ctx=40, detail_right_ctx=40, attrs=None, structs='',
            detail_ctx_incr=60):
        spec = detail_context_spec(
            corp, pos, hitlen=hitlen, detail_left_ctx=detail_left_ctx, detail_right_ctx=detail_right_ctx,
            attrs=attrs, structs=structs, max_ctx=MAX_REGION_SIZE - hitlen)
        ans = await self._regions(corp, spec.attrs, spec.structs, spec.regions)
        regions = ans.get('regions') or []
        regions = [r or [] for r in regions] + [[]] * (len(spec.regions) - len(regions))
        return build_detail_context(corp, spec, regions, detail_ctx_incr=detail_ctx_incr)

    async def full_ref(self, corp, pos):
        skip = settings.get('corpora', 'speech_segment_struct_attr')
        refs = full_ref_attrs(corp, skip)
        values = {}
        if refs:
            ans = await self._regions(corp, '', '', [], refs=refs, refs_pos=pos)
            values = ans.get('refs') or {}
        return full_ref_data(corp, pos, values, skip)

    async def token_attrs(self, corp, pos, num_tokens, attrs):
        posattrs = [a for a in attrs if a and '.' not in a]
        refs = [a for a in attrs if a and '.' in a]
        region = [pos, pos + max(1, num_tokens)]
        reqs = [
            self._regions(corp, a, '', [region], refs=refs if i == 0 else (), refs_pos=pos)
            for i, a in enumerate(posattrs)]
        if not posattrs and refs:
            reqs.append(self._regions(corp, '', '', [], refs=refs, refs_pos=pos))
        answers = await asyncio.gather(*reqs)
        ans = {}
        for attr, data in zip(posattrs, answers):
            regions = data.get('regions') or [[]]
            tokens = tokens2strclass(regions[0] or [])
            ans[attr] = ' '.join(' '.join(t['str'] for t in tokens).split())
        ref_values = (answers[0].get('refs') or {}) if answers else {}
        for r in refs:
            ans[r] = ref_values.get(r, '')
        return ans

    async def matching_structattr(self, corp, struct, attr, val, search_attr):
        query = '<{struct} {attr}="{val}">[]'.format(struct=struct, attr=attr, val=_cql_str(val))
        try:
            ans = await self._client.post(
                '/freqs-ml', corp.corpname,
                dict(MQueryConcordanceService.request_base(corp, [{'op': 'query', 'q': query}]),
                     levels=[{'attr': f'{struct}.{search_attr}', 'ctx': '0'}], flimit=1,
                     maxItems=MATCHING_STRUCTATTR_LIMIT))
        except MQueryQueryError:  # e.g. an unknown attribute (as Manatee's AttrNotFound)
            return [], 0, 0
        size = int(ans.get('concSize', 0))
        values = sorted({v for item in ans.get('items') or [] for v in (item.get('values') or [])[:1]})
        return values, size, min(size, MATCHING_STRUCTATTR_LIMIT)
