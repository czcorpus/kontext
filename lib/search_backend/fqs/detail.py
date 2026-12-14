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
Details of individual corpus positions as provided by Pando:

* a wider context of a hit: GET /context?pos=&left=&right=
  (Pando provides plain word forms only - no other attributes and no structure
  tags, i.e. 'attrs' and 'structs' of a request are not applied)
* a full reference: GET /context?pos=&regions=1 (attributes of the innermost
  region of each structure at the position)
* values of an attribute of structures matching another attribute:
  a program `A = <struct attr="val">[]; count A by <struct>_<search_attr>`
"""

import asyncio
import logging
import sys
from typing import Any, Dict, List, Optional, Tuple

import settings

from ..abstract import DetailService
from .client import PandoClient, PandoQueryError
from .corpus import FqsKCorpus
from .texttypes import pando_structattr

MATCHING_STRUCTATTR_LIMIT = 1_000_000


def _cql_str(value: str) -> str:
    return value.replace('\\', '\\\\').replace('"', '\\"')


def _maxdetail(corp: FqsKCorpus) -> int:
    """the same interpretation of MAXDETAIL and MAXCONTEXT as in conclib.get_detail_context"""
    try:
        maxdetail = int(corp.get_conf('MAXDETAIL') or 0)
        if maxdetail == 0:
            maxdetail = int(corp.get_conf('MAXCONTEXT') or 0)
            if maxdetail == 0:
                maxdetail = sys.maxsize
    except ValueError:
        maxdetail = 0
    return maxdetail


class FqsDetailService(DetailService):

    def __init__(self, client: PandoClient):
        self._client = client

    async def _context(self, corp: FqsKCorpus, pos: int, left: int, right: int, regions: bool = False):
        params = {'pos': pos, 'left': left, 'right': right}
        if regions:
            params['regions'] = 1
        return await self._client.get(corp.corpname, '/context', params)

    async def detail_context(
            self, corp, pos, hitlen=1, detail_left_ctx=40, detail_right_ctx=40, attrs=None, structs='',
            detail_ctx_incr=60):
        maxdetail = _maxdetail(corp)
        if maxdetail:
            detail_left_ctx = min(detail_left_ctx, maxdetail)
            detail_right_ctx = min(detail_right_ctx, maxdetail)
        detail_left_ctx = min(detail_left_ctx, pos)
        # (Pando refuses positions beyond the corpus end, Manatee just ends the region there)
        reg_hitlen = max(1, min(hitlen, corp.size - pos))
        # Pando returns the context as strings of space-separated tokens, which cannot
        # be split reliably (some corpora contain tokens with spaces), so the left context,
        # the hit and the right context are fetched separately
        left_req = self._context(corp, pos, detail_left_ctx, 0)
        right_req = self._context(corp, pos + reg_hitlen - 1, 0, detail_right_ctx)
        if reg_hitlen > 1:
            left_ans, right_ans, kwic_ans = await asyncio.gather(
                left_req, right_req, self._context(corp, pos, 0, reg_hitlen - 1))
            kwic = ' '.join(x for x in (kwic_ans.get('match', ''), kwic_ans.get('right', '')) if x)
        else:
            left_ans, right_ans = await asyncio.gather(left_req, right_req)
            kwic = left_ans.get('match', '')
        content = []
        if left_ans.get('left'):
            content.append({'str': left_ans['left'], 'class': ''})
        content.append({'str': kwic, 'class': 'coll'})
        if right_ans.get('right'):
            content.append({'str': right_ans['right'], 'class': ''})

        refbase = [('pos', pos)]
        if hitlen != 1:
            refbase.append(('hitlen', hitlen))
        return {
            'wrapdetail': '',
            'content': content,
            'expand_left_args': dict(
                refbase + [('detail_left_ctx', detail_left_ctx + detail_ctx_incr),
                           ('detail_right_ctx', detail_right_ctx)]),
            'expand_right_args': dict(
                refbase + [('detail_left_ctx', detail_left_ctx),
                           ('detail_right_ctx', detail_right_ctx + detail_ctx_incr)]),
            'righttoleft': corp.get_conf('RIGHTTOLEFT'),
            'pos': pos,
            'maxdetail': maxdetail,
        }

    async def full_ref(self, corp, pos):
        ans = await self._context(corp, pos, 0, 0, regions=True)
        regions: Dict[str, Dict[str, str]] = ans.get('regions') or {}
        skip = settings.get('corpora', 'speech_segment_struct_attr')
        refs: List[Tuple[str, str]] = []
        for name in (corp.get_conf('FULLREF') or '').split(','):
            if not name or name == skip:
                continue
            if name == '#':
                refs.append(('#', str(pos)))
            else:
                struct, _, attr = name.partition('.')
                refs.append((name, (regions.get(struct) or {}).get(attr, '')))
        data: Dict[str, Any] = {
            'Refs': [
                {'name': 'Token number' if n == '#' else (corp.get_conf(f'{n}.LABEL') or n), 'val': v}
                for n, v in refs]}
        for n, v in refs:
            data[n.replace('.', '_')] = v
        return data

    async def token_attrs(self, corp, pos, num_tokens, attrs):
        posattrs = [a for a in attrs if a and '.' not in a]
        refs = [a for a in attrs if a and '.' in a]
        ans = {}
        for a in posattrs:
            if a != 'word':
                # Pando provides plain word forms only
                logging.getLogger(__name__).warning(
                    'Pando backend cannot provide values of positional attribute %s', a)
                ans[a] = ''
        reqs = []
        if 'word' in posattrs:
            reg_hitlen = max(1, min(num_tokens, corp.size - pos))
            reqs.append(self._context(corp, pos, 0, reg_hitlen - 1))
        if refs:
            reqs.append(self._context(corp, pos, 0, 0, regions=True))
        answers = list(await asyncio.gather(*reqs))
        if 'word' in posattrs:
            word_ans = answers.pop(0)
            ans['word'] = ' '.join(x for x in (word_ans.get('match', ''), word_ans.get('right', '')) if x)
        if refs:
            regions: Dict[str, Dict[str, str]] = answers.pop(0).get('regions') or {}
            for r in refs:
                struct, _, attr = r.partition('.')
                ans[r] = (regions.get(struct) or {}).get(attr, '')
        return ans

    async def matching_structattr(self, corp, struct, attr, val, search_attr):
        program = (
            f'A = <{struct} {attr}="{_cql_str(val)}">[]; '
            f'count A by {pando_structattr(f"{struct}.{search_attr}")}')
        try:
            ans = await self._client.post(
                corp.corpname, '/run',
                {'cql': program, 'dialect': 'manatee-cql', 'limit': MATCHING_STRUCTATTR_LIMIT,
                 'group_limit': MATCHING_STRUCTATTR_LIMIT})
        except PandoQueryError:  # e.g. an unknown attribute (as Manatee's AttrNotFound)
            return [], 0, 0
        rows = ans.get('rows', [])
        size = sum(int(row.get('count', 0)) for row in rows)
        values = sorted(str(row['key']) for row in rows if row.get('key') not in (None, ''))
        return values, size, min(size, MATCHING_STRUCTATTR_LIMIT)
