# Copyright(c) 2015 Charles University, Faculty of Arts,
#                   Department of Linguistics
# Copyright(c) 2015 Tomas Machalek <tomas.machalek@gmail.com>
# Copyright(c) 2022 Martin Zimandl <martin.zimandl@gmail.com>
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
# Foundation, Inc., 51 Franklin Street, Fifth Floor, Boston, MA  02110-1301, USA.

from dataclasses import asdict
from typing import Any, Dict, List, Optional, Tuple

import plugins
import settings
from action.argmapping.subcorpus import (
    CreateSubcorpusArgs, CreateSubcorpusRawCQLArgs, CreateSubcorpusWithinArgs)
from action.errors import FunctionNotSupported, UserReadableException
from action.model.corpus import CorpusActionModel
from bgcalc.task import AsyncTaskStatus
from corplib.abstract import create_new_subc_ident
from corplib.fallback import ErrorCorpus
from texttypes.model import TextTypeCollector
import logging


class SubcorpusError(Exception):
    pass


class SubcorpusActionModel(CorpusActionModel):

    TASK_TIME_LIMIT = settings.get_int('calc_backend', 'task_time_limit', 300)

    async def _get_query_specification(self, form_type: str) -> Tuple[CreateSubcorpusArgs, Optional[List[Tuple[str, str]]]]:
        # handles default values
        specification_args = {
            'description': "",
            'aligned_corpora': [],
            **self._req.json,
        }
        tt_query = None
        if form_type == 'tt-sel':
            specification = CreateSubcorpusArgs(**specification_args)
            corpus_info = await self.get_corpus_info(specification.corpname)
            # For aligned corpora, we cannot rely on original user selection as it in general
            # does not provide any information about alignment. So in this case, we convert
            # the selection to a list of works/documents which are always either aligned or not.
            if (plugins.runtime.LIVE_ATTRIBUTES.exists
                    and await plugins.runtime.LIVE_ATTRIBUTES.instance.is_enabled_for(
                        self.plugin_ctx, [specification.corpname])  # TODO here we skip aligned corpora which is debatable
                    and len(specification.aligned_corpora) > 0):
                if corpus_info.metadata.label_attr and corpus_info.metadata.id_attr:
                    sel_match = await plugins.runtime.LIVE_ATTRIBUTES.instance.get_attr_values(
                        self.plugin_ctx, corpus=self.corp,
                        attr_map=specification.text_types,
                        aligned_corpora=specification.aligned_corpora,
                        limit_lists=False)
                    sel_attrs = {}
                    for k, vals in sel_match.attr_values.items():
                        # for aligned subc., we are interested only in document IDs
                        if k == corpus_info.metadata.label_attr:
                            k = corpus_info.metadata.id_attr
                            if '.' in k and type(vals) is list: # just to make sure we use listed item
                                sel_attrs[k] = [v[1] for v in vals]
                            else:
                                sel_attrs[k] = []
                                logging.getLogger(__name__).error(
                                    f'Encountered a non-list bib_id attribute selection (corpus: {corpus_info.id})')
                    tt_query = TextTypeCollector(self.corp, sel_attrs).get_query()
                    tmp = ['<%s %s />' % item for item in tt_query]
                    full_cql = ' within '.join(tmp)
                    specification.text_types_cql = f'aword,[] within {full_cql}'
                else:
                    raise FunctionNotSupported(
                        'Corpus must have a bibliography item defined to support this function')
            else:
                tt_query = TextTypeCollector(self.corp, specification.text_types).get_query()
                tmp = ['<%s %s />' % item for item in tt_query]
                full_cql = ' within '.join(tmp)
                specification.text_types_cql = f'aword,[] within {full_cql}'
        elif form_type == 'within':
            specification = CreateSubcorpusWithinArgs(**specification_args)
        elif form_type == 'cql':
            specification = CreateSubcorpusRawCQLArgs(**specification_args)
        else:
            raise UserReadableException(f'Invalid form type provided - "{form_type}"')
        if not specification.subcname:
            raise UserReadableException(self._req.translate('No subcorpus name specified!'))
        return specification, tt_query

    async def create_subcorpus(self) -> Dict[str, Any]:
        """
        Create a new subcorpus based on submitted data.

        Returns:
            list of async task related to unfinished corpora
        """
        form_type = self._req.json['form_type']
        author = self.plugin_ctx.user_dict
        specification, tt_query = await self._get_query_specification(form_type)

        if self.corp.subcorpus_id and not isinstance(self.corp, ErrorCorpus):
            if not self.corp.is_draft:
                raise UserReadableException('Cannot modify finished subcorpus', 422)
            subc_id = self.corp.portable_ident
            replace_existing = True
        else:
            subc_id = await create_new_subc_ident(self.subcpath, self.corp.corpname)
            replace_existing = False

        self.search_backend.require('subcorpora')
        task = await self.search_backend.subcorpora.create(
            corp=self.corp, subc_id=subc_id, specification=specification, tt_query=tt_query, author=author,
            replace_existing=replace_existing, time_limit=self.TASK_TIME_LIMIT)
        if task is not None:
            await self.store_async_task(AsyncTaskStatus(
                status=task.status, ident=task.ident, category=AsyncTaskStatus.CATEGORY_SUBCORPUS,
                label=f'{self.args.corpname}/{specification.subcname}',
                args=dict(
                    subcname=specification.subcname,
                    corpname=self.args.corpname,
                    usesubcorp=subc_id.id
                )))

        unfinished_corpora = [at for at in (await self.get_async_tasks(
            category=AsyncTaskStatus.CATEGORY_SUBCORPUS)) if not at.is_finished()]
        return dict(processed_subc=[uc.to_dict() for uc in unfinished_corpora])

    async def create_subcorpus_draft(self):
        """
        creates or updates subcorpus draft
        """
        form_type = self._req.json['form_type']
        specification, _ = await self._get_query_specification(form_type)
        usesubcorp = self._req.json.get('usesubcorp')
        with plugins.runtime.SUBC_STORAGE as sr:
            if not usesubcorp:
                subc_id = await create_new_subc_ident(self.subcpath, self.corp.corpname)
                await sr.create(
                    ident=subc_id.id,
                    author=self.plugin_ctx.user_dict,
                    size=specification.size,
                    public_description=specification.description,
                    data=specification,
                    is_draft=True)
                return dict(subc_id=asdict(subc_id))
            else:
                await sr.update_draft(ident=usesubcorp, author=self.plugin_ctx.user_dict, size=0, public_description=specification.description, data=specification, aligned=specification.aligned_corpora)
                return dict(subc_id={'id': usesubcorp, 'corpus_name': self.corp.corpname})
