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
Subcorpora of corpora served by MQuery.

The subcorpus data (Manatee's ranges file) are created and stored by MQuery
as a saved subcorpus (POST /tools/subcorpus/{corpus}/{subcorpus}) with the same
ID as the KonText's subcorpus. The definition (SubcorpusRecord) is stored by
the 'subc_storage' plug-in as for any other backend.

The subcorpus is created the same way as KonText's Manatee backend does it:
- text types of a single structure => structures matching a "within" query (fast)
- other variants => positions of a concordance (text types of more structures,
  "within" conditions, raw CQL)
"""

import logging
from typing import Any, Dict, List, Optional

from action.errors import UserReadableException

from ..abstract import SubcorpusService, UnsupportedBackendFeature
from .client import MQueryClient, MQueryError, MQueryQueryError

SUBC_PATH = '/tools/subcorpus'


def _strip_aword(cql: str) -> str:
    cql = cql.strip()
    return cql[len('aword,'):] if cql.startswith('aword,') else cql


def within_query(within: List[Dict[str, Any]]) -> Optional[str]:
    """
    A CQL query for KonText's "within" conditions ([{negated, structure_name, attribute_cql}, ...]).
    Returns None for an empty list.
    """
    parts = [
        '{} <{} {} />'.format('!within' if item.get('negated') else 'within', item['structure_name'],
                              item['attribute_cql'])
        for item in within if item]
    if not parts:
        return None
    return '[] ' + ' '.join(parts)


def creation_request(specification, tt_query) -> Dict[str, Any]:
    """
    An MQuery request body creating a subcorpus according to a specification
    as submitted by a user (CreateSubcorpusArgs, CreateSubcorpusWithinArgs, CreateSubcorpusRawCQLArgs)
    """
    if getattr(specification, 'text_types', None) is not None:
        if tt_query and len(tt_query) == 1:
            return {'structure': tt_query[0][0], 'structQuery': tt_query[0][1]}
        if specification.text_types_cql:
            return {'q': _strip_aword(specification.text_types_cql)}
    elif getattr(specification, 'within', None) is not None:
        q = within_query(specification.within)
        if q:
            return {'q': q}
    elif getattr(specification, 'cql', None):
        return {'q': '[] ' + specification.cql.strip()}
    raise UserReadableException('Empty subcorpus specification', code=422)


class MQuerySubcorpusService(SubcorpusService):

    def __init__(self, client: MQueryClient):
        self._client = client

    async def create(
            self, corp, subc_id, specification, tt_query, author, replace_existing=False, time_limit=None):
        import plugins

        if specification.has_aligned_corpora():
            raise UnsupportedBackendFeature(
                f'Subcorpora with aligned corpora are not supported by the search backend "{corp.backend_id}"')
        body = dict(creation_request(specification, tt_query), replace=replace_existing)
        try:
            ans = await self._client.post_item(SUBC_PATH, corp.corpname, subc_id.id, body)
        except MQueryQueryError as ex:
            if ex.status == 422:
                raise UserReadableException('Empty subcorpus', code=422)
            raise
        with plugins.runtime.SUBC_STORAGE as sr:
            await sr.create(
                ident=subc_id.id,
                author=author,
                size=int(ans['size']),
                public_description=specification.description,
                data=specification)
        return None

    async def delete_data(self, subc_id):
        try:
            await self._client.delete_item(SUBC_PATH, subc_id.corpus_name, subc_id.id)
        except MQueryError as ex:
            # (as with Manatee, a failed data removal does not prevent the subcorpus from being deleted)
            logging.getLogger(__name__).warning(
                f'Failed to delete MQuery data of subcorpus {subc_id.corpus_name}/{subc_id.id}: {ex}')
