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

import time
from typing import Any, Dict, List, Optional, Tuple

from corplib.abstract import AbstractKCorpus

from ..abstract import BACKEND_MQUERY


def _split_list(v: str) -> List[str]:
    return [x.strip() for x in (v or '').split(',') if x.strip()]


class MQueryCorpusInfo:
    """
    Corpus information as provided by MQuery's /info and /registry
    """

    def __init__(self, info: Dict[str, Any], registry: Dict[str, str]):
        data = info.get('corpus', {}).get('data', {})
        self.raw_info = data
        self.registry = dict(registry)
        self.size: int = int(data.get('size', 0))
        self.posattr_sizes = {a['name']: int(a.get('size', 0)) for a in data.get('attrList') or []}
        self.struct_sizes = {s['name']: int(s.get('size', 0)) for s in data.get('structList') or []}
        self.posattrs = _split_list(registry.get('ATTRLIST')) or list(self.posattr_sizes.keys())
        self.structs = _split_list(registry.get('STRUCTLIST')) or list(self.struct_sizes.keys())
        self.structattrs = _split_list(registry.get('STRUCTATTRLIST'))


class MQueryKCorpus(AbstractKCorpus):
    """
    A corpus served by MQuery. The configuration (get_conf) mirrors the corpus
    registry file as exported by MQuery's /registry endpoint so it behaves just
    like the corresponding Manatee corpus.
    """

    def __init__(
            self, corpname: str, info: MQueryCorpusInfo, backend_id: str = BACKEND_MQUERY):
        self._corpname = corpname
        self._backend_id = backend_id
        self._info = info
        self._loaded_at = time.time()
        self._conf = dict(info.registry)
        # server-side paths are not exported by MQuery
        self._conf['PATH'] = ''
        self._conf['VIRTUAL'] = ''

    @property
    def mquery_info(self) -> MQueryCorpusInfo:
        return self._info

    @property
    def loaded_at(self) -> float:
        return self._loaded_at

    @property
    def corpname(self) -> str:
        return self._corpname

    @property
    def human_readable_corpname(self) -> str:
        return self._conf.get('NAME') or self._corpname

    @property
    def portable_ident(self):
        return self._corpname

    @property
    def backend_id(self) -> str:
        return self._backend_id

    @property
    def cache_key(self) -> str:
        return f'mquery:{self._corpname.lower()}'

    @property
    def created(self):
        return None

    @property
    def author(self):
        return None

    @property
    def author_id(self):
        return -1

    @property
    def description(self):
        return None

    def get_conf(self, key: str) -> Any:
        return self._conf.get(key, '')

    def get_conffile(self) -> Optional[str]:
        # (the same as with Manatee where the registry file name is the corpus name)
        return self._corpname

    @property
    def size(self) -> int:
        return self._info.size

    @property
    def search_size(self) -> int:
        return self._info.size

    def get_info(self) -> Optional[str]:
        return self._conf.get('INFO')

    def get_posattr_size(self, name: str) -> int:
        return self._info.posattr_sizes.get(name, 0)

    def get_struct_size(self, name: str) -> int:
        return self._info.struct_sizes.get(name, 0)

    def get_struct_range(self, struct: str, pos: int) -> Optional[Tuple[int, int]]:
        return None

    @property
    def subcorpus_id(self) -> Optional[str]:
        return None

    @property
    def subcorpus_name(self) -> Optional[str]:
        return None

    @property
    def is_draft(self) -> bool:
        return False

    @property
    def mquery_subcorpus(self) -> Optional[str]:
        """
        An ID of a saved subcorpus to be passed to MQuery (None for a whole corpus)
        """
        return None

    @property
    def corp_mtime(self):
        async def awaitable():
            return self._loaded_at
        return awaitable()

    def get_posattrs(self) -> List[str]:
        return list(self._info.posattrs)

    def get_structattrs(self) -> List[str]:
        return list(self._info.structattrs)

    def get_structs(self) -> List[str]:
        return list(self._info.structs)


class MQueryKSubcorpus(MQueryKCorpus):
    """
    A subcorpus of a corpus served by MQuery. The subcorpus data are stored
    by MQuery as a saved subcorpus (with the same ID as the KonText's subcorpus).
    Its ID is passed along with each request.

    A draft subcorpus has no data and behaves like the whole corpus
    (just like Manatee's KSubcorpus does for drafts).
    """

    def __init__(self, parent: MQueryKCorpus, data_record):
        super().__init__(parent.corpname, parent.mquery_info, backend_id=parent.backend_id)
        self._data_record = data_record

    def __str__(self):
        return f'MQueryKSubcorpus(corpname={self.corpname}, subcorpus_id={self.subcorpus_id})'

    @property
    def mquery_subcorpus(self) -> Optional[str]:
        return None if self.is_draft else self._data_record.id

    @property
    def portable_ident(self):
        return self._data_record

    @property
    def cache_key(self) -> str:
        return f'mquery:{self._corpname.lower()}/{self._data_record.id}'

    @property
    def subcorpus_id(self) -> Optional[str]:
        return self._data_record.id

    @property
    def subcorpus_name(self) -> Optional[str]:
        return getattr(self._data_record, 'name', None)

    @property
    def is_draft(self) -> bool:
        return bool(getattr(self._data_record, 'is_draft', False))

    @property
    def created(self):
        return getattr(self._data_record, 'created', None)

    @property
    def author(self):
        return getattr(self._data_record, 'author_fullname', None)

    @property
    def author_id(self):
        return getattr(self._data_record, 'author_id', None)

    @property
    def description(self):
        return getattr(self._data_record, 'public_description', None)

    @property
    def source_description(self):
        return self.description

    @property
    def search_size(self) -> int:
        """
        The subcorpus size (as in Manatee, 'size' is the size of the whole corpus)
        """
        if not self.is_draft and getattr(self._data_record, 'size', None):
            return int(self._data_record.size)
        return super().search_size
