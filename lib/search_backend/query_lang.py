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
Query parts KonText generates itself (text type restrictions, filters
created from frequency results) written in the query language of the
search backend serving a corpus (SearchBackend.query_language):

* manatee-cql: within <doc (genre="A" | genre="B") & year="1990" />
* pando-cql:   within doc_genre="A|B" within doc_year="1990"
"""

import re
from typing import Any, Dict, List, Tuple

from strings import escape_attr_val

from .abstract import QUERY_LANG_PANDO

_PATTERN_SPECIAL = re.compile(r'[\\.^$|?*+()\[\]{}]')


def literal_pattern(value: str) -> str:
    """
    A Pando (full-match) pattern matching just the provided value
    """
    return _PATTERN_SPECIAL.sub(r'\\\g<0>', value)


def quote_pattern(pattern: str) -> str:
    # Pando takes a quoted pattern's raw text, only the quote character must be escaped
    return '"{}"'.format(pattern.replace('"', '\\"'))


def pando_text_type_conds(text_types: Dict[str, Any]) -> List[Tuple[str, str, str, str]]:
    """
    KonText's text types selection ({'doc.genre': ['fiction', ...], '!doc.year': [...],
    'doc.title': {'regexp': '...'}}) => a list of (struct, attr, op, pattern)
    """
    from texttypes.model import StructAttr
    ans = []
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
        ans.append((sa.struct, sa.attr, op, pattern))
    return ans


def text_types_within(corp, text_types: Dict[str, Any], lang: str) -> str:
    """
    Create "within" clauses restricting a query to the selected text types
    (an empty string for no selection).

    Args:
        corp: a corpus the query is for
        text_types: KonText's text types selection (see TextTypeCollector)
        lang: a query language (see QUERY_LANG_* in search_backend.abstract)
    """
    if lang == QUERY_LANG_PANDO:
        # Pando's within accepts just one region attribute condition, but more "within"
        # clauses on the same structure refer to the same region (as Manatee's "&")
        return ' '.join(
            f'within {struct}_{attr}{op}{quote_pattern(pattern)}'
            for struct, attr, op, pattern in pando_text_type_conds(text_types))
    from texttypes.model import TextTypeCollector
    return ' '.join(f'within <{struct} {expr} />' for struct, expr in TextTypeCollector(corp, text_types).get_query())


def struct_attr_filter_query(struct: str, attr: str, value: str, lang: str) -> str:
    """
    A query matching any position within a structure with the attribute set
    to the value (used in p/n filters created from text type frequencies)
    """
    if lang == QUERY_LANG_PANDO:
        return f'[] within {struct}_{attr}={quote_pattern(literal_pattern(value))}'
    return f'[] within <{struct} {attr}="{escape_attr_val(value)}" />'
