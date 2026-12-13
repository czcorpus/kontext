# Copyright (c) 2003-2009  Pavel Rychly
# Copyright (c) 2014-2026  Charles University, Faculty of Arts,
#                          Department of Linguistics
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
An engine-independent part of a concordance line detail ("wider context")
calculation. A search backend only has to provide raw contents of corpus
regions in Manatee's CorpRegion format (alternating strings and their classes).
"""

import sys
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Sequence, Tuple

from kwiclib.common import tokens2strclass


@dataclass
class DetailContextSpec:
    """
    DetailContextSpec specifies corpus regions needed to build a detail context
    and keeps the partial result.
    """
    attrs: str
    """comma-separated positional attributes (as expected by CorpRegion)"""

    structs: str
    """comma-separated structures (as expected by CorpRegion)"""

    regions: List[Tuple[int, int]]
    """regions (in this order): left, kwic, right, left part of kwic, right part of kwic"""

    pos: int
    hitlen: int
    detail_left_ctx: int
    detail_right_ctx: int
    data: Dict[str, Any] = field(default_factory=dict)


def _maxdetail(corp) -> int:
    try:
        maxdetail = int(corp.get_conf('MAXDETAIL'))
        if maxdetail == 0:
            maxdetail = int(corp.get_conf('MAXCONTEXT'))
            if maxdetail == 0:
                maxdetail = sys.maxsize
    except:
        maxdetail = 0
    return maxdetail


def detail_context_spec(
        corp, pos: int, hitlen: int = 1, detail_left_ctx: int = 40, detail_right_ctx: int = 40,
        attrs: Optional[Sequence[str]] = None, structs: str = '', max_ctx: Optional[int] = None) -> DetailContextSpec:
    """
    Determine regions required to build a detail context of a position.

    Args:
        max_ctx: an optional backend's limit of the left and right context
    """
    data = {}
    wrapdetail = corp.get_conf('WRAPDETAIL')
    if wrapdetail:
        data['wrapdetail'] = '<%s>' % wrapdetail
        if not wrapdetail in structs.split(','):
            data['deletewrap'] = True
        structs = wrapdetail + ',' + structs
    else:
        data['wrapdetail'] = ''
    maxdetail = _maxdetail(corp)
    if maxdetail:
        if detail_left_ctx > maxdetail:
            detail_left_ctx = maxdetail
        if detail_right_ctx > maxdetail:
            detail_right_ctx = maxdetail
    if max_ctx is not None:
        detail_left_ctx = min(detail_left_ctx, max_ctx)
        detail_right_ctx = min(detail_right_ctx, max_ctx)
    if detail_left_ctx > pos:
        detail_left_ctx = pos
    data['maxdetail'] = maxdetail
    # we get left and right overlapping regions with kwic region to get also structures between regions
    regions = [
        (pos - detail_left_ctx, pos + 1),
        (pos, pos + hitlen),
        (pos + hitlen - 1, pos + hitlen + detail_right_ctx),
        (pos, pos + 1),
        (pos + hitlen - 1, pos + hitlen),
    ]
    return DetailContextSpec(
        attrs='word' if attrs is None else ','.join(attrs), structs=structs, regions=regions, pos=pos,
        hitlen=hitlen, detail_left_ctx=detail_left_ctx, detail_right_ctx=detail_right_ctx, data=data)


def build_detail_context(
        corp, spec: DetailContextSpec, raw_regions: Sequence[Sequence[str]],
        detail_ctx_incr: int = 60) -> Dict[str, Any]:
    """
    Build a detail context out of raw regions (in CorpRegion format) as specified by spec.regions
    """
    data = dict(spec.data)
    region_left, region_kwic, region_right, left_kwic_parts, right_kwic_parts = [
        tokens2strclass(r) for r in raw_regions]
    for seg in region_left + region_kwic + region_right:
        seg['str'] = seg['str'].replace('===NONE===', '')

    # here we subtract kwic region from left and right regions...
    for index, lkp in enumerate(reversed(left_kwic_parts)):
        if region_left[-1 - index]['str'].endswith(lkp['str']):
            region_left[-1 - index]['str'] = region_left[-1 - index]['str'].rsplit(lkp['str'], 1)[0]

    for index, rkp in enumerate(right_kwic_parts):
        if region_right[index]['str'].startswith(rkp['str']):
            region_right[index]['str'] = region_right[index]['str'].split(rkp['str'], 1)[-1]

    # ...and remove empty strings
    region_left = [v for v in region_left if v['str']]
    region_right = [v for v in region_right if v['str']]

    for seg in region_kwic:
        if not seg['class']:
            seg['class'] = 'coll'
    data['content'] = region_left + region_kwic + region_right
    refbase = [('pos', spec.pos)]
    if spec.hitlen != 1:
        refbase.append(('hitlen', spec.hitlen))
    data['expand_left_args'] = dict(refbase + [('detail_left_ctx', spec.detail_left_ctx + detail_ctx_incr),
                                               ('detail_right_ctx', spec.detail_right_ctx)])
    data['expand_right_args'] = dict(refbase + [('detail_left_ctx', spec.detail_left_ctx),
                                                ('detail_right_ctx', spec.detail_right_ctx + detail_ctx_incr)])
    data['righttoleft'] = corp.get_conf('RIGHTTOLEFT')
    data['pos'] = spec.pos
    return data


def full_ref_data(corp, pos: int, values: Dict[str, str], skip_attr: Optional[str],
                  translator=lambda x: x) -> Dict[str, Any]:
    """
    Build a "full reference" response out of values of the FULLREF attributes at a position
    """
    data = {}
    refs = [(n == '#' and ('#', str(pos)) or (n, values.get(n, '')))
            for n in full_ref_attrs(corp, skip_attr, include_pos=True)]
    data['Refs'] = [{'name': n == '#' and translator('Token number') or corp.get_conf(f'{n}.LABEL') or n,
                     'val': v} for n, v in refs]
    for n, v in refs:
        data[n.replace('.', '_')] = v
    return data


def full_ref_attrs(corp, skip_attr: Optional[str], include_pos: bool = False) -> List[str]:
    """
    Attributes of the FULLREF configuration (optionally without the '#' position item)
    """
    return [n for n in corp.get_conf('FULLREF').split(',')
            if n != skip_attr and (include_pos or n != '#')]
