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
Subcorpora of corpora served by Pando.

A subcorpus is kept only as its KonText definition (a SubcorpusRecord stored
by the 'subc_storage' plug-in: text types, "within" conditions or a raw CQL).
For each request, the definition is translated into a Pando subcorpus definition
(pando/wiki/PANDO-CQL-Reference.md, "Subcorpora") which is sent along with
the request ("subcorpus": {"definition", "mode": "use", "name"}). Pando resolves
the definition and caches the resolved token ranges, so nothing has to be created
or deleted on the Pando/FQS side. With the "use" mode, the subcorpus becomes
"the corpus" for the request (sizes, ipm, collocation statistics refer to the subcorpus).

Translation:
- text types => region filters, e.g. r:<doc> :: r.doc_genre = "fiction|poetry" & r.doc_year != "1990"
  (several structures => an intersection of the filters);
- within conditions => MANATEE [] within <struct attr_cql/> (an intersection of positive
  conditions, negated ones are subtracted);
- raw CQL => MANATEE [] <cql>
"""

import re
from typing import Any, Dict, List, Optional, Tuple

from action.errors import UserReadableException
from texttypes.model import StructAttr

from ..abstract import SubcorpusService, UnsupportedBackendFeature
from .client import PandoClient, PandoQueryError

SUBC_MODE = 'use'

_PATTERN_SPECIAL = re.compile(r'[\\.^$|?*+()\[\]{}]')


def literal_pattern(value: str) -> str:
    """
    A Pando (full-match) pattern matching just the provided value
    """
    return _PATTERN_SPECIAL.sub(r'\\\g<0>', value)


def quote_pattern(pattern: str) -> str:
    # Pando takes a quoted pattern's raw text, only the quote character must be escaped
    return '"{}"'.format(pattern.replace('"', '\\"'))


def _region_filter(struct: str, conds: List[Tuple[str, str, str]]) -> str:
    ans = f'r:<{struct}>'
    for i, (attr, op, pattern) in enumerate(conds):
        ans += ' :: ' if i == 0 else ' & '
        ans += f'r.{struct}_{attr} {op} {quote_pattern(pattern)}'
    return ans


def _intersection(items: List[str]) -> str:
    if len(items) == 1:
        return items[0]
    return ' & '.join(f'({item})' for item in items)


def text_types_definition(text_types: Dict[str, Any]) -> Optional[str]:
    """
    Translate KonText's text types selection ({'doc.genre': ['fiction', ...], '!doc.year': [...],
    'doc.title': {'regexp': '...'}}) into a Pando subcorpus definition (see TextTypeCollector
    for the Manatee variant). Returns None for an empty selection.
    """
    structs: Dict[str, List[Tuple[str, str, str]]] = {}
    for key, values in text_types.items():
        sa = StructAttr.get(key)
        op = '!=' if sa.exclude else '='
        if isinstance(values, list):
            values = [str(v) for v in values]
            if len(values) == 0:
                continue
            pattern = '|'.join(literal_pattern(v) for v in values)
        elif isinstance(values, dict) and 'regexp' in values:
            pattern = values['regexp']
        else:
            pattern = literal_pattern(str(values))
        structs.setdefault(sa.struct, []).append((sa.attr, op, pattern))
    if len(structs) == 0:
        return None
    return _intersection([_region_filter(struct, conds) for struct, conds in structs.items()])


def within_definition(within: List[Dict[str, Any]]) -> Optional[str]:
    """
    Translate KonText's "within" conditions ([{negated, structure_name, attribute_cql}, ...])
    into a Pando subcorpus definition. Returns None for an empty list.
    """
    positive = []
    negative = []
    for item in within:
        if not item:
            continue
        expr = f'MANATEE [] within <{item["structure_name"]} {item["attribute_cql"]} />'
        (negative if item.get('negated') else positive).append(expr)
    if not positive and not negative:
        return None
    ans = _intersection(positive) if positive else 'MANATEE []'
    if negative:
        ans = f'({ans})' + ''.join(f' - ({expr})' for expr in negative)
    return ans


def cql_definition(cql: str) -> str:
    return f'MANATEE [] {cql.strip()}'


def pando_definition(
        text_types: Optional[Dict[str, Any]] = None,
        within: Optional[List[Dict[str, Any]]] = None,
        cql: Optional[str] = None) -> Optional[str]:
    """
    Create a Pando subcorpus definition out of KonText's subcorpus specification
    (the variants are mutually exclusive). Returns None if there is no specification.
    """
    if text_types:
        return text_types_definition(text_types)
    if within:
        return within_definition(within)
    if cql:
        return cql_definition(cql)
    return None


def request_field(name: str, definition: str) -> Dict[str, Any]:
    """
    The "subcorpus" field of a Pando request (/run, /query)
    """
    return {'definition': definition, 'mode': SUBC_MODE, 'name': name}


def specification_definition(specification) -> Optional[str]:
    """
    Pando definition of a subcorpus specification as submitted by a user
    (CreateSubcorpusArgs, CreateSubcorpusWithinArgs, CreateSubcorpusRawCQLArgs)
    """
    return pando_definition(
        text_types=getattr(specification, 'text_types', None),
        within=getattr(specification, 'within', None),
        cql=getattr(specification, 'cql', None))


class FqsSubcorpusService(SubcorpusService):
    """
    The service only validates a subcorpus definition and finds out its size.
    There are no subcorpus data stored on the Pando side.
    """

    def __init__(self, client: PandoClient):
        self._client = client

    async def resolve_size(self, corp, subc_name: str, definition: str) -> int:
        """
        Let Pando resolve the definition and return the subcorpus size in tokens
        (the resolution is cached by Pando so following requests are fast).
        To obtain the size, a cheap query (matching nothing) is run within the subcorpus.
        """
        attr = corp.pando_info.pando_posattrs[0]
        ans = await self._client.post(
            corp.corpname, '/run',
            {'cql': f'A = [{attr}="__kontext_size_probe__"]; size A', 'subcorpus': request_field(subc_name, definition)},
            full_answer=True)
        info = ans.get('subcorpus')
        if not isinstance(info, dict) or 'tokens' not in info:
            raise PandoQueryError('The search backend did not report a subcorpus size')
        return int(info['tokens'])

    async def create(
            self, corp, subc_id, specification, tt_query, author, replace_existing=False, time_limit=None):
        import plugins

        if specification.has_aligned_corpora():
            raise UnsupportedBackendFeature(
                'Subcorpora with aligned corpora are not supported by the search backend "fqs"')
        definition = specification_definition(specification)
        if definition is None:
            raise UnsupportedBackendFeature('Empty subcorpus specification')
        size = await self.resolve_size(corp, subc_id.id, definition)
        if size == 0:
            raise UserReadableException('Empty subcorpus', code=422)
        with plugins.runtime.SUBC_STORAGE as sr:
            await sr.create(
                ident=subc_id.id,
                author=author,
                size=size,
                public_description=specification.description,
                data=specification)
        return None

    async def delete_data(self, subc_id):
        pass  # nothing is stored on the Pando side
