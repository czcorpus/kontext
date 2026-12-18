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
A corpus served by Pando. There is no Manatee registry for such a corpus,
its configuration is derived from Pando's /info answer. To keep KonText's
code working, the configuration is exposed using Manatee registry keys
(ATTRLIST, STRUCTATTRLIST, FULLREF,...) and Manatee naming conventions
(Pando's "form" attribute is presented as "word", structural attributes
are named "struct.attr").
"""

import time
from typing import Any, Dict, List, Optional, Tuple

from corplib.abstract import AbstractKCorpus

from ..abstract import BACKEND_FQS, QUERY_LANG_PANDO

INFO_CACHE_TTL_SECS = 300

# Pando's name of the "word" attribute
PANDO_WORD_ATTR = 'form'


def posattr_to_kontext(name: str, all_names: List[str]) -> str:
    if name == PANDO_WORD_ATTR and 'word' not in all_names:
        return 'word'
    return name


def posattr_to_pando(name: str, all_pando_names: List[str]) -> str:
    if name == 'word' and 'word' not in all_pando_names and PANDO_WORD_ATTR in all_pando_names:
        return PANDO_WORD_ATTR
    return name


class PandoCorpusInfo:
    """
    A normalized information about a Pando corpus (as obtained from /info)
    """

    def __init__(self, info: Dict[str, Any]):
        self.raw = info
        self.size: int = int(info.get('size', info.get('tokens', 0)))
        self._pando_posattrs = [a['name'] for a in info.get('attributes', [])]
        self.posattr_sizes: Dict[str, int] = {
            posattr_to_kontext(a['name'], self._pando_posattrs): int(a.get('vocab', 0))
            for a in info.get('attributes', [])}
        self.posattrs: List[str] = list(self.posattr_sizes.keys())
        self.structs: List[str] = []
        self.struct_sizes: Dict[str, int] = {}
        self.structattrs: List[str] = []
        self.structattr_sizes: Dict[str, int] = {}
        for struct in info.get('structures', []):
            if int(struct.get('regions', 0)) == 0:
                continue
            self.structs.append(struct['name'])
            self.struct_sizes[struct['name']] = int(struct['regions'])
            for attr in struct.get('region_attrs', [{'name': a} for a in struct.get('attrs', [])]):
                full = f'{struct["name"]}.{attr["name"]}'
                self.structattrs.append(full)
                self.structattr_sizes[full] = int(attr.get('vocab', 0))

    @property
    def pando_posattrs(self) -> List[str]:
        return self._pando_posattrs


class FqsKCorpus(AbstractKCorpus):

    def __init__(
            self, corpname: str, info: PandoCorpusInfo, conf_overrides: Optional[Dict[str, Any]] = None,
            backend_id: str = BACKEND_FQS, query_language: str = QUERY_LANG_PANDO):
        self._corpname = corpname
        self._backend_id = backend_id
        self._query_language = query_language
        self._info = info
        self._loaded_at = time.time()
        self._conf = self._mk_conf(conf_overrides or {})

    def _mk_conf(self, overrides: Dict[str, Any]) -> Dict[str, Any]:
        info = self._info
        doc_struct = 'doc' if 'doc' in info.structs else (info.structs[0] if info.structs else '')
        doc_attrs = [a for a in info.structattrs if a.startswith(f'{doc_struct}.')]
        conf = {
            'NAME': self._corpname,
            'ENCODING': 'UTF-8',
            'ATTRLIST': ','.join(info.posattrs),
            'STRUCTLIST': ','.join(info.structs),
            'STRUCTATTRLIST': ','.join(info.structattrs),
            'DEFAULTATTR': 'word' if 'word' in info.posattrs else (info.posattrs[0] if info.posattrs else ''),
            'DOCSTRUCTURE': doc_struct,
            'FULLREF': ','.join(doc_attrs),
            'SHORTREF': doc_struct,  # as Manatee's default (refs like 'doc#12')
            'SUBCORPATTRS': ','.join(info.structattrs),
            'FREQTTATTRS': '',
            'STRUCTCTX': doc_struct,
            'WRAPDETAIL': '',
            'MAXCONTEXT': '0',
            'MAXDETAIL': '0',
            'ALIGNED': '',
            'RIGHTTOLEFT': '',
            'NONWORDRE': '[^[:alpha:]].*',
            'LANGUAGE': '',
            'INFO': '',
            'VIRTUAL': '',
            'PATH': '',
        }
        conf.update(overrides)
        return conf

    @property
    def pando_info(self) -> PandoCorpusInfo:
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
        return f'fqs:{self._corpname.lower()}'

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
        return None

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
        # not available synchronously; see DetailService of the FQS backend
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
    def pando_subcorpus(self) -> Optional[Dict[str, Any]]:
        """
        The "subcorpus" field of Pando requests (None for a whole corpus)
        """
        return None

    @property
    def query_language(self) -> str:
        """
        The language (Pando's dialect) queries of the corpus are sent in
        """
        return self._query_language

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


class FqsKSubcorpus(FqsKCorpus):
    """
    A subcorpus of a corpus served by Pando. The subcorpus is defined by
    a SubcorpusRecord (from the 'subc_storage' plug-in) translated into
    a Pando subcorpus definition which is sent with each request.

    A draft subcorpus (or a subcorpus record without a definition) behaves
    like the whole corpus (just like Manatee's KSubcorpus does for drafts).
    """

    def __init__(self, parent: FqsKCorpus, data_record, pando_definition: Optional[str]):
        super().__init__(
            parent.corpname, parent.pando_info, backend_id=parent.backend_id, query_language=parent.query_language)
        self._conf = dict(parent._conf)
        self._data_record = data_record
        self._pando_definition = pando_definition

    def __str__(self):
        return f'FqsKSubcorpus(corpname={self.corpname}, subcorpus_id={self.subcorpus_id})'

    @property
    def pando_definition(self) -> Optional[str]:
        return self._pando_definition

    @property
    def pando_subcorpus(self) -> Optional[Dict[str, Any]]:
        if not self._pando_definition:
            return None
        return {'definition': self._pando_definition, 'mode': 'use', 'name': self.subcorpus_id}

    @property
    def portable_ident(self):
        return self._data_record

    @property
    def cache_key(self) -> str:
        return f'fqs:{self._corpname.lower()}/{self._data_record.id}'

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
    def size(self) -> int:
        if self._pando_definition and getattr(self._data_record, 'size', None):
            return int(self._data_record.size)
        return super().size

    @property
    def search_size(self) -> int:
        return self.size
