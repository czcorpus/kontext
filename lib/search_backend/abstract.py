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

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Dict, FrozenSet, List, Optional, Sequence, Tuple, Union

from action.errors import UserReadableException
from dataclasses_json import dataclass_json

if TYPE_CHECKING:
    from action.argmapping.keywords import KeywordsFormArgs
    from action.argmapping.subcorpus import (
        CreateSubcorpusArgs, CreateSubcorpusRawCQLArgs, CreateSubcorpusWithinArgs)
    from action.argmapping.wordlist import WordlistFormArgs
    from bgcalc.coll_calc import CalculateCollsResult, CollCalcArgs
    from bgcalc.freqs.types import Freq2DCalcArgs, FreqCalcArgs, FreqCalcResult
    from bgcalc.task import AsyncTaskStatus
    from conclib.abstract import AbstractConcordance
    from conclib.freq import FreqDispersionBin
    from corplib.abstract import AbstractKCorpus, SubcorpusIdent
    from kwiclib.common import AbstractKwic

# a concordance "recipe" - KonText's chain of concordance operations
# (e.g. ('aword,[lemma="dog"]', 'p0 0 1 [tag="J.*"]', 's word/i 1<0'))
ConcQuery = Sequence[str]

# search backend types (a configuration may contain multiple named instances of a type)
BACKEND_MANATEE = 'manatee'
BACKEND_FQS = 'fqs'
BACKEND_PANDO = 'pando'
BACKEND_MQUERY = 'mquery'

# query languages (dialects of CQL) a backend reads queries (incl. KonText-generated parts) in
QUERY_LANG_MANATEE = 'manatee-cql'
QUERY_LANG_PANDO = 'pando-cql'


class UnsupportedBackendFeature(UserReadableException):
    """
    Raised when an action requires a feature the respective
    search backend does not provide.
    """

    def __init__(self, message: str):
        super().__init__(message, code=422)


class IncompatibleBackendsError(UserReadableException):
    """
    Raised when an action combines corpora served by different
    search backends (aligned corpora, reference corpus,...).
    """

    def __init__(self, message: str):
        super().__init__(message, code=422)


# concordance operation codes as used in KonText's query chain ("q" argument);
# the first character of an operation item
ALL_CONC_OPS = frozenset('qaspnPNrfDFxXdgat')


@dataclass_json
@dataclass(frozen=True)
class BackendCapabilities:
    """
    Describes which KonText features a search backend supports.
    The information is also passed to the client so it can hide/disable
    respective UI components.
    """
    conc_ops: FrozenSet[str] = ALL_CONC_OPS
    aligned_corpora: bool = True
    freqs: bool = True
    collocations: bool = True
    coll_measures: str = 'tm3lspdrf'
    """
    Manatee-style codes of supported collocation measures
    (t: T-score, m: MI, 3: MI3, l: log likelihood, s: min. sensitivity,
    p: MI.log_f, d: logDice, r: rel. freq., f: abs. freq.)
    """
    dispersion: bool = True
    wordlist: bool = True
    keywords: bool = True
    pquery: bool = True
    subcorpora: bool = True
    line_groups: bool = True

    def supports_conc_op(self, op: str) -> bool:
        return op[:1] in self.conc_ops

    def to_client(self):
        ans = self.to_dict()
        ans['conc_ops'] = sorted(self.conc_ops)
        return ans


@dataclass
class CalcTask:
    """
    A reference to an unfinished asynchronous calculation
    (e.g. a worker task)
    """
    ident: str
    status: str


@dataclass
class ListCalcResult:
    """
    A result of a word list or keywords calculation. The calculated
    data are stored in respective result caches (see bgcalc.wordlist
    and bgcalc.keywords).
    """
    aux_data_tasks: List['AsyncTaskStatus'] = field(default_factory=list)
    """
    If not empty, the backend must prepare auxiliary data first
    (e.g. Manatee's subcorpus frequency files). The client should
    wait for the tasks and submit the calculation again.
    """
    aux_data_calc_running: bool = False
    """
    The auxiliary data are being calculated by an earlier request
    """

    @property
    def aux_data_avail(self) -> bool:
        return not self.aux_data_tasks and not self.aux_data_calc_running


@dataclass
class ConcCalcStatus:
    """
    Status of a concordance calculation as reported to the client
    """
    finished: bool
    concsize: int
    fullsize: int
    relconcsize: float
    arf: Optional[float]


class ConcordanceService(ABC):
    """
    ConcordanceService calculates, caches and reads concordances.
    A concordance is always fully described by its query chain (q)
    which allows any implementation to (re)calculate it if needed.
    """

    @abstractmethod
    async def get_conc(
            self,
            corp: 'AbstractKCorpus',
            user_id: int,
            q: Optional[ConcQuery] = None,
            fromp: int = 0,
            pagesize: int = 0,
            asnc: int = 0,
            handle_as_slow_query: bool = False,
            cutoff: int = 0) -> 'AbstractConcordance':
        """
        Get (from cache) or calculate a concordance.

        Args:
            corp: a respective corpus
            user_id: database user ID
            q: a query chain
            fromp: a page offset (along with pagesize, it determines how much
                of the result must be available before the function returns)
            pagesize: a page size in lines
            asnc: level of asynchronicity
                0 = wait for the whole concordance
                1 = wait for a minimal readable concordance and continue in background
                2 = return an "initial" (empty) concordance and calculate in background
            handle_as_slow_query: force background processing
            cutoff: max. concordance size (0 = unlimited)
        """
        pass

    @abstractmethod
    async def require_existing_conc(
            self, corp: 'AbstractKCorpus', q: ConcQuery, cutoff: int) -> 'AbstractConcordance':
        """
        Load an already calculated (finished) concordance. It is used by
        functions working on top of concordances (freqs, colls,...).

        Raises:
            ConcNotFoundException: the concordance must be calculated first
                (this triggers the client's "restore_conc" flow)
            UnreadableConcordanceException: the concordance is not ready yet or it has failed
        """
        pass

    @abstractmethod
    async def get_calc_status(self, corp: 'AbstractKCorpus', q: ConcQuery, cutoff: int) -> ConcCalcStatus:
        """
        Get a status of a (possibly running) concordance calculation.

        Raises:
            NotFoundException: no such calculation found
            any calculation error
        """
        pass

    @abstractmethod
    async def get_stored_size(
            self, corp: 'AbstractKCorpus', q: ConcQuery,
            cutoff: int) -> Union[Tuple[int, int], Tuple[None, None]]:
        """
        Get size and full size (the two differ for an implicitly sampled concordance)
        of an already calculated concordance (e.g. for a description of individual
        operations of a query chain). Returns (None, None) if the size is not known.
        """
        pass

    @abstractmethod
    def kwic(
            self,
            corp: 'AbstractKCorpus',
            conc: 'AbstractConcordance',
            all_corp_merged_posattrs: Dict[str, List[Tuple[str, bool]]]) -> 'AbstractKwic':
        """
        Create a KWIC lines producer for a concordance
        """
        pass


class FreqService(ABC):
    """
    FreqService calculates frequency distributions of concordances.

    Frequency criteria (fcrit) use Manatee's notation for all the backends
    (e.g. 'lemma/i 0~0>0', 'word/e 1<0', 'doc.txtype 0'); a non-Manatee
    backend is expected to translate them.
    """

    @abstractmethod
    async def calculate(self, args: 'FreqCalcArgs') -> Dict[str, Any]:
        """
        Calculate (or fetch from cache) a frequency distribution and return
        a requested page of it (keys: lastpage, data (FreqResultData), fcrit)
        """
        pass

    @abstractmethod
    async def calculate_raw(self, args: 'FreqCalcArgs') -> 'FreqCalcResult':
        """
        Calculate a complete frequency distribution. This is intended for
        functions working on top of frequencies (e.g. paradigmatic queries).
        """
        pass

    @abstractmethod
    async def calculate_2d(self, args: 'Freq2DCalcArgs') -> Dict[str, Any]:
        """
        Calculate a two-dimensional frequency distribution (contingency table)
        """
        pass

    @abstractmethod
    async def dispersion(self, conc: 'AbstractConcordance', resolution: int) -> List['FreqDispersionBin']:
        """
        Calculate distribution of concordance hits within the corpus
        (the corpus is split into 'resolution' bins of the same size)
        """
        pass


class CollService(ABC):
    """
    CollService calculates collocation profiles of concordances
    """

    @abstractmethod
    async def calculate(self, args: 'CollCalcArgs') -> 'CalculateCollsResult':
        pass


class DetailService(ABC):
    """
    DetailService provides detailed information about individual positions
    (tokens) of a corpus.
    """

    @abstractmethod
    async def detail_context(
            self,
            corp: 'AbstractKCorpus',
            pos: int,
            hitlen: int = 1,
            detail_left_ctx: int = 40,
            detail_right_ctx: int = 40,
            attrs: Optional[List[str]] = None,
            structs: str = '',
            detail_ctx_incr: int = 60) -> Dict[str, Any]:
        """
        Get a wider context of a position (a hit) including arguments
        for possible further context expansion.
        """
        pass

    @abstractmethod
    async def full_ref(self, corp: 'AbstractKCorpus', pos: int) -> Dict[str, Any]:
        """
        Get values of all the reference attributes (see FULLREF) for a position
        """
        pass

    @abstractmethod
    async def token_attrs(
            self, corp: 'AbstractKCorpus', pos: int, num_tokens: int, attrs: Sequence[str]) -> Dict[str, str]:
        """
        Get values of attributes of tokens [pos, pos + num_tokens). For a positional
        attribute, the value is a space-separated list of values of all the tokens.
        For a structural attribute (struct.attr), the value is the value of the structure
        at the position pos.
        """
        pass

    @abstractmethod
    async def matching_structattr(
            self, corp: 'AbstractKCorpus', struct: str, attr: str, val: str,
            search_attr: str) -> Tuple[List[str], int, int]:
        """
        Find values of search_attr of structures where attr == val.
        Returns (values, number of found values, number of used values).
        """
        pass


class StructNormsCalculator(ABC):
    """
    Calculates sizes of corpus parts (structures) matching
    individual structural attribute values. An instance is bound
    to a concrete structure and a concrete type of "size".
    """

    @abstractmethod
    async def compute_norm(self, attrname: str, value: str) -> int:
        pass


class TextTypesService(ABC):
    """
    TextTypesService provides information about text types
    (= values of structural attributes) of corpora.
    """

    @abstractmethod
    async def values(
            self,
            corp: 'AbstractKCorpus',
            subcorpattrs: str,
            maxlistsize: int,
            shrink_list: Sequence[str] = (),
            collator_locale: Optional[str] = None) -> List[Dict[str, Any]]:
        """
        Get values of structural attributes as specified by subcorpattrs
        (Manatee's SUBCORPATTRS notation, e.g. 'doc.txtype,doc.author|text.id')
        """
        pass

    @abstractmethod
    def norms_calc(self, corp: 'AbstractKCorpus', structname: str, subcnorm: str) -> StructNormsCalculator:
        """
        Create a calculator of structure sizes ("norms").

        Args:
            corp: a corpus
            structname: a structure name (e.g. 'doc')
            subcnorm: a type of the size - 'freq' (number of structures),
                'tokens' (number of tokens) or a name of a numeric structural
                attribute (e.g. 'wordcount')
        """
        pass


class SubcorpusService(ABC):
    """
    SubcorpusService materializes subcorpora within a search backend.

    Subcorpus definitions (SubcorpusRecord) are engine-independent
    and they are stored by the 'subc_storage' plug-in. A backend
    is responsible for creating (and deleting) its own data
    of a subcorpus (e.g. Manatee's .subc files).
    """

    @abstractmethod
    async def create(
            self,
            corp: 'AbstractKCorpus',
            subc_id: 'SubcorpusIdent',
            specification: Union['CreateSubcorpusArgs', 'CreateSubcorpusWithinArgs', 'CreateSubcorpusRawCQLArgs'],
            tt_query: Optional[List[Tuple[str, str]]],
            author: Dict[str, Any],
            replace_existing: bool = False,
            time_limit: Optional[int] = None) -> Optional[CalcTask]:
        """
        Create a subcorpus and store its definition via the subc_storage plug-in.

        Args:
            corp: a parent corpus
            subc_id: an identifier of the new subcorpus
            specification: a subcorpus specification as submitted by a user
            tt_query: a text types-based specification in form of (structure, within_query)
                (if the subcorpus is defined via text types)
            author: a user creating the subcorpus
            replace_existing: if True, any existing data of the subcorpus are removed first
                (e.g. when a draft is turned into a subcorpus)
            time_limit: max. time (in seconds) of an asynchronous calculation

        Returns:
            None if the subcorpus has been created synchronously, otherwise
            a reference to a running calculation (in such case, the subcorpus
            record is stored by the calculation once finished)
        """
        pass

    @abstractmethod
    async def delete_data(self, subc_id: 'SubcorpusIdent'):
        """
        Delete backend's data of a subcorpus. Subcorpus definition
        (stored in the subc_storage plug-in) is not affected.
        """
        pass


class WordlistService(ABC):
    """
    WordlistService calculates word lists. Results are stored in the word
    list result cache (see bgcalc.wordlist.require_existing_wordlist).
    """

    @abstractmethod
    async def calculate(
            self, corp: 'AbstractKCorpus', form: 'WordlistFormArgs', user_id: int) -> ListCalcResult:
        """
        Calculate a word list and wait for the result.
        """
        pass

    @abstractmethod
    async def submit(self, corp: 'AbstractKCorpus', form: 'WordlistFormArgs') -> CalcTask:
        """
        Start a word list calculation without waiting for the result.
        """
        pass

    @abstractmethod
    async def aux_data_status(self, corp: 'AbstractKCorpus', attrname: str) -> float:
        """
        Get a progress (0..100) of auxiliary data preparation as triggered
        by calculate() (see ListCalcResult.aux_data_tasks).
        """
        pass


class KeywordsService(ABC):
    """
    KeywordsService calculates keywords of a corpus compared to a reference corpus.
    Results are stored in the keywords result cache (see bgcalc.keywords.require_existing_keywords).
    """

    @abstractmethod
    async def calculate(
            self, corp: 'AbstractKCorpus', form: 'KeywordsFormArgs', user_id: int, max_items: int) -> ListCalcResult:
        """
        Calculate keywords and wait for the result. The reference (sub)corpus
        is specified by the form (ref_corpname, ref_usesubcorp).
        """
        pass

    @abstractmethod
    async def submit(self, corp: 'AbstractKCorpus', form: 'KeywordsFormArgs', max_items: int) -> CalcTask:
        """
        Start a keywords calculation without waiting for the result.
        """
        pass


class SearchBackend(ABC):
    """
    SearchBackend represents a search engine serving one or more corpora.

    It is being gradually populated with engine-specific services
    (concordance calculation, frequencies, collocations,...) which
    are currently called directly by KonText's actions.
    """

    @property
    @abstractmethod
    def ident(self) -> str:
        """
        An ID of the backend instance (as defined in the configuration)
        """
        pass

    @property
    @abstractmethod
    def backend_type(self) -> str:
        """
        A type of the backend (see BACKEND_* constants)
        """
        pass

    @property
    @abstractmethod
    def capabilities(self) -> BackendCapabilities:
        pass

    @property
    def query_language(self) -> str:
        """
        The language (see QUERY_LANG_* constants) the backend reads queries in. KonText
        writes the query parts it generates itself (text types, filters) in this language
        and the client validates/highlights user queries accordingly.
        """
        return QUERY_LANG_MANATEE

    @property
    @abstractmethod
    def conc(self) -> ConcordanceService:
        pass

    @property
    @abstractmethod
    def freqs(self) -> FreqService:
        pass

    @property
    @abstractmethod
    def colls(self) -> CollService:
        pass

    @property
    @abstractmethod
    def detail(self) -> DetailService:
        pass

    @property
    @abstractmethod
    def texttypes(self) -> TextTypesService:
        pass

    @property
    @abstractmethod
    def subcorpora(self) -> SubcorpusService:
        pass

    @property
    @abstractmethod
    def wordlist(self) -> WordlistService:
        pass

    @property
    @abstractmethod
    def keywords(self) -> KeywordsService:
        pass

    def require(self, feature: str):
        """
        Raise UnsupportedBackendFeature in case the backend does not
        support a feature (= a boolean attribute of BackendCapabilities)
        """
        if not getattr(self.capabilities, feature, False):
            raise UnsupportedBackendFeature(
                f'Function "{feature}" is not supported by the search backend "{self.ident}"')

    def export_client_conf(self):
        return dict(
            ident=self.ident, type=self.backend_type, capabilities=self.capabilities.to_client(),
            query_language=self.query_language)
