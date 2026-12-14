# Copyright (c) 2003-2009  Pavel Rychly
# Copyright (c) 2014 Charles University, Faculty of Arts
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

import itertools
import math
import re
from collections import defaultdict
from dataclasses import InitVar, asdict, dataclass, field
from typing import Any, Dict, List, Mapping, Optional, Tuple, Union

import manatee
from conclib.common import KConc
from conclib.empty import InitialConc
from corplib.corpus import AbstractKCorpus
from kwiclib.common import (
    AbstractKwic, AttrRole, KwicPageData, MergedPosAttrs, Pagination, SortCritType,
    lngrp_sortcrit, pair, tokens2strclass)
from kwiclib.mlfilter import ml_filter_test
from plugin_types.corparch.corpus import MLPositionFilter

LabelMapType = List[Dict[str, List[Dict[str, Union[str, int]]]]]


def format_labelmap(labelmap: Mapping[str, str], separator: str = '.') -> LabelMapType:
    # TODO analyze purpose of this function (it seems to be not used)
    matrix: Dict[str, List[Tuple[SortCritType, str, str]]] = defaultdict(list)
    for n, lab in labelmap.items():
        if lab:
            pref = lab.split(separator)[0]
            matrix[pref].append((lngrp_sortcrit(lab), lab, n))
    prefixes = [(lngrp_sortcrit(p), p) for p in matrix.keys()]
    prefixes.sort()
    lines: LabelMapType = []
    for s, pref in prefixes:
        line = matrix[pref]
        line.sort()
        lines.append(
            {'Items': [{'n': n, 'lab': lab} for (s, lab, n) in line]})
    return lines


class EmptyKWiclines:

    def nextline(self):
        return False


@dataclass
class KwicLinesArgs:
    """
    note: please see KwicPageArgs attributes for more information
    """
    speech_segment: Optional[str] = None
    fromline: Optional[int] = None
    toline: Optional[int] = None
    leftctx: str = '-5'
    rightctx: str = '5'
    attrs: str = 'word'
    ctxattrs: str = 'word'
    refs: str = '#'
    user_structs: str = 'p'
    labelmap: Dict[str, str] = field(default_factory=dict)
    righttoleft: bool = False
    alignlist: List[AbstractKCorpus] = field(default_factory=list)
    attr_vmode: str = 'visible-kwic'
    base_attr: str = 'word'
    structs: str = 'p'
    ml_position_filters: Dict[str, MLPositionFilter] = field(default_factory=dict)

    def copy(self, **kw):
        ans = KwicLinesArgs()
        for k, v in list(self.__dict__.items()):
            setattr(ans, k, v)
        for k, v in list(kw.items()):
            setattr(ans, k, v)
        return ans


@dataclass
class KwicPageArgs:
    argmapping: InitVar[Dict[str, Any]]

    base_attr: str

    # 2-tuple sets a name of a speech attribute and structure (struct, attr) or None if speech is not present
    speech_attr: Optional[Tuple[str, str]] = None

    # page number (starts from 1)
    fromp: int = 1

    # first line of the listing (starts from 0)
    line_offset: int = 0

    # how many characters/positions/whatever_struct_attrs display on the left side; Use 'str' type!
    leftctx: str = '-5'

    # how many characters/positions/whatever_struct_attrs display on the right side; Use 'str' type!
    rightctx: str = '5'

    # positional attributes to be displayed for KWIC (word, lemma, tag,...)
    attrs: str = 'word'

    # positional attributes to be displayed for non-KWIC tokens (word, lemma, tag)
    ctxattrs: str = 'word'

    # references (text type information derived from structural attributes) to be displayed
    refs: str = '#'

    # structures to be displayed
    structs: str = 'p'

    # number of lines per page
    pagesize: int = 40

    # ???
    labelmap: Dict[str, str] = field(default_factory=dict)

    # whether the text flows from right to left
    righttoleft: bool = False

    # list of aligned corpora
    alignlist: List[AbstractKCorpus] = field(default_factory=list)

    # whether display ===EMPTY=== or '' in case a value is empty
    hidenone: int = 0

    # determine whether the non-word attributes should be rendered directly or as a meta-data
    attr_vmode:  str = 'visible-kwic'

    # multilayer align corpora
    ml_position_filters: Dict[str, MLPositionFilter] = field(default_factory=dict)

    # needed positional attributes but not to be displayed
    internal_attrs: List[str] = field(default_factory=list)

    # merged attrs with roles
    merged_attrs: MergedPosAttrs = field(default_factory=MergedPosAttrs)
    merged_ctxattrs: MergedPosAttrs = field(default_factory=MergedPosAttrs)

    def __post_init__(self, argmapping: Dict[str, Any]):
        for k, v in argmapping.items():
            if hasattr(self, k):
                setattr(self, k, self._import_val(k, v))
        self.ctxattrs = self.attrs

    def _import_val(self, k, v):
        t = type(getattr(self, k))
        if t is int:
            return int(v)
        elif t is float:
            return float(v)
        elif t is str:
            return v if v is not None else ''
        else:
            return v

    def to_dict(self):
        return asdict(self)

    def calc_fromline(self):
        return (self.fromp - 1) * self.pagesize + self.line_offset

    def calc_toline(self):
        return self.fromp * self.pagesize + self.line_offset

    def create_kwicline_args(self, **kw) -> KwicLinesArgs:
        for attr in self.attrs.split(','):
            self.merged_attrs.set_role(attr, AttrRole.USER)
        for ctxattr in self.ctxattrs.split(','):
            self.merged_ctxattrs.set_role(ctxattr, AttrRole.USER)
        for attr in self.internal_attrs:
            self.merged_attrs.set_role(attr, AttrRole.INTERNAL)
            self.merged_ctxattrs.set_role(attr, AttrRole.INTERNAL)

        ans = KwicLinesArgs()
        ans.speech_segment = self.speech_attr
        ans.fromline = self.calc_fromline()
        ans.toline = self.calc_toline()
        ans.leftctx = self.leftctx
        ans.rightctx = self.rightctx
        ans.attrs = ','.join(self.merged_attrs)
        ans.ctxattrs = ','.join(self.merged_ctxattrs)
        ans.refs = self.refs
        ans.structs = self.structs
        ans.labelmap = self.labelmap
        ans.righttoleft = self.righttoleft
        ans.alignlist = self.alignlist
        ans.attr_vmode = self.attr_vmode
        ans.ml_position_filters = self.ml_position_filters
        for k, v in list(kw.items()):
            setattr(ans, k, v)
        return ans


def aligned_only_view_args(args: KwicLinesArgs) -> KwicLinesArgs:
    """
    View arguments of an aligned corpus which is not part of the concordance
    (i.e. it has no query) - only the aligned text is shown
    """
    return args.copy(leftctx='0', rightctx='0', attrs='word', ctxattrs='')


class Kwic(AbstractKwic):
    """
    Manatee-based KWIC related data preparation utilities
    """

    def __init__(self, corpus: AbstractKCorpus, conc: KConc, all_corp_merged_posattrs: Dict[str, List[Tuple[str, bool]]]):
        self.corpus = corpus
        self.conc = conc
        self.all_corp_merged_posattrs = all_corp_merged_posattrs

    async def kwicpage(self, args: KwicPageArgs) -> KwicPageData:
        """
        Generates template data for page displaying provided concordance

        arguments:
            args -- a KwicArgs instance

        returns:
        KwicPageData converted into a dict
        """
        attrs = args.attrs.split(',')
        for corpname, avail in self.all_corp_merged_posattrs.items():
            self.all_corp_merged_posattrs[corpname] = [x for x in avail if x[0] in attrs]
        args.refs = getattr(args, 'refs', '').replace('.MAP_OUP', '')  # to be removed ...
        try:
            fromp = int(args.fromp)
            if fromp < 1:
                fromp = 1
        except:
            fromp = 1

        out = KwicPageData()
        out.merged_attrs = list(args.merged_attrs.items())
        out.merged_ctxattrs = list(args.merged_ctxattrs.items())
        pagination = Pagination()
        pagination.first_page = 1
        out.Lines = self.kwiclines(args.create_kwicline_args(), self.corpus.corpname)
        self.add_aligns(out, args.create_kwicline_args(speech_segment=None))
        if len(out.CorporaColumns) == 0:
            out.CorporaColumns = [dict(n=self.corpus.corpname, label=self.corpus.get_conf('NAME'))]
            out.KWICCorps = [self.corpus.corpname]

        if args.labelmap:
            out.GroupNumbers = format_labelmap(args.labelmap)
        if fromp > 1:
            pagination.prev_page = fromp - 1
        if args.pagesize <= 0:
            raise ValueError('pagesize must be > 0')
        if self.conc.size() > args.pagesize:
            out.fromp = fromp
            numofpages = math.ceil(self.conc.size() / args.pagesize) if self.conc.size() > 0 else 1
            if numofpages < 30:
                out.Page = [{'page': x} for x in range(1, numofpages + 1)]
            if fromp < numofpages:
                pagination.next_page = fromp + 1
            pagination.last_page = numofpages
        else:
            pagination.last_page = 1

        out.concsize = self.conc.size()

        if self.corpus.subcorpus_id:
            out.result_arf = None
        else:
            out.result_arf = round(self.conc.compute_ARF(), 2)

        corpsize = self.corpus.search_size
        out.result_relative_freq = round(
            self.conc.size() / (float(corpsize) / 1e6), 2)
        if args.hidenone:
            for line, part in itertools.product(out.Lines, ('Kwic', 'Left', 'Right')):
                for item in line[part]:
                    item['str'] = item['str'].replace('===NONE===', '')
        out.pagination = pagination.export()
        out.merged_attrs = list(args.merged_attrs.items())
        out.merged_ctxattrs = list(args.merged_ctxattrs.items())
        return out

    def add_aligns(self, result: KwicPageData, args: KwicLinesArgs):
        """
        Adds lines from aligned corpora. Method modifies passed KwicPageData instance by setting
        respective attributes.

        arguments:
        result -- KwicPageData type is required
        """
        def create_empty_cell():
            return {'rightsize': 0, 'hitlen': ';hitlen=9', 'Right': [], 'Kwic': [], 'linegroup': '_', 'leftsize': 0,
                    'ref': '', 'rightspace': '', 'leftspace': '', 'kwiclen': 0, 'toknum': None,
                    'Left': []}

        def fix_length(arr, length):
            return arr + [create_empty_cell() for _ in range(length - len(arr))]

        if not args.alignlist:
            return
        al_lines = []
        corps_with_colls = self._get_concordance_corpora()
        result.KWICCorps = [c for c in corps_with_colls]
        if self.corpus.corpname not in result.KWICCorps:
            result.KWICCorps = [self.corpus.corpname] + result.KWICCorps
        result.CorporaColumns = [dict(n=c.get_conffile(), label=c.get_conf('NAME') or c.get_conffile())
                                 for c in [self.conc.orig_corp] + args.alignlist]
        for al_corp in args.alignlist:
            al_corpname = al_corp.get_conffile()
            if al_corpname in corps_with_colls:
                al_lines.append(self._aligned_kwiclines(args, al_corpname, True))
            else:
                # an aligned corpus without a query - just the aligned text is shown
                al_lines.append(self._aligned_kwiclines(
                    aligned_only_view_args(args), al_corpname, False))
        self._reset_aligned()
        # It appears that Manatee returns lists of different lengths in case some translations
        # are missing at the end of a concordance. Following block fixes this issue.
        al_lines_fixed = [fix_length(item, len(result.Lines)) for item in al_lines]
        aligns = list(zip(*al_lines_fixed))
        for i, line in enumerate(result.Lines):
            line['Align'] = aligns[i]

    def _get_concordance_corpora(self) -> List[str]:
        """
        Return names of corpora which are part of the concordance (i.e. the main
        corpus and aligned corpora used in the query, e.g. `within corp2: [...]`)
        in Manatee's Concordance.get_aligned order.
        """
        corps_with_colls = manatee.StrVector()
        self.conc.get_aligned(corps_with_colls)
        return [c for c in corps_with_colls]

    def _aligned_kwiclines(self, args: KwicLinesArgs, al_corpname: str, in_conc: bool):
        """
        Create KWIC lines of an aligned corpus. If the corpus is not part
        of the concordance (in_conc), it is added.
        """
        if in_conc:
            self.conc.switch_aligned(al_corpname)
        else:
            self.conc.switch_aligned(self.conc.orig_corp.get_conffile())
            self.conc.add_aligned(al_corpname)
            self.conc.switch_aligned(al_corpname)
        return self.kwiclines(args, al_corpname)

    def _reset_aligned(self):
        # now we reset the main corpus so the provider of the "self.conc" instance
        # is not confused by a hidden state change.
        self.conc.switch_aligned(self.conc.orig_corp.get_conffile())

    def separate_speech_struct_from_tag(self, speech_segment, text):
        """
        Removes structural attribute related to speech file identification.
        E.g. getting input "<seg foo=bar speechfile=1234.wav time=1234>lorem ipsum</seg>" and
        having configuration directive "speech_segment == seg.speechfile" the function
        returns "<seg foo=bar time=1234>lorem ipsum</seg>"

        arguments:
        speech_segment -- 2-tuple (struct_name, attr_name)
        text -- a string to be processed

        returns:
        2-tuple (modified string, structural attribute value)
        """
        import re

        if self.speech_segment_has_audio(speech_segment):
            pattern = r"^(<%s\s+.*)%s=([^\s>]+)(\s.+|>)$" % tuple(speech_segment)
            srch = re.search(pattern, text)
            if srch is not None:
                return srch.group(1).rstrip() + srch.group(3), srch.group(2)
        return text, ''

    @staticmethod
    def remove_tag_from_line(line, tag_name):
        """
        arguments:
        line -- list of dicts containing at least the key 'str'
          line as used in postproc_kwicline
        tag_name -- str

        returns:
        the same object as the 'line' parameter
        """
        import re

        for item in line:
            item['str'] = re.sub('<%s[^>]*>' % tag_name, '', re.sub(
                '</%s>' % tag_name, '', item['str']))
        return line

    @staticmethod
    def line_parts_contain_speech(line_left, line_right):
        """
        Tests whether the line's left and right parts contain speech information
        """
        for fragment in line_left + line_right:
            if 'open_link' in fragment or 'close_link' in fragment:
                return True
        return False

    def update_speech_boundaries(self, speech_segment, line, column, filter_speech_tag, prev_speech_id=None):
        """
        arguments:
        speech_attr -- 2-tuple (struct_name, attr_name)
        line -- list of dicts {'str': '...', 'class': '...'}
        column -- str, one of {'left', 'kwic', 'right'}; specifies position according to KWIC
        filter_speech_tag -- if True then whole speech tag is removed else only its 'speech attribute'
        prev_speech_id -- str identifier of the previously processed speech segment

        | left                 | kwic                     | right     |
        ---------------------------------------------------------------
        |  <sp>....</sp> <sp>..|..</sp> <sp>..</sp> <sp>..|..</sp>    |

        Returns:
        2-tuple: modified line and the last speech id (which is necessary to obtain proper speech ID in case of partial
        segment on the "left" part of a concordance line and similarly in case of a partial segment on the "right"
        part of a concordance line).

        """
        newline = []
        speech_struct_str = speech_segment[0] if speech_segment and len(
            speech_segment) > 0 else None
        fragment_separator = '<%s' % speech_struct_str
        last_fragment = None
        last_speech_id = prev_speech_id

        for item in line:
            fragments = [x for x in re.split('(<%s[^>]*>|</%s>)' % (speech_struct_str, speech_struct_str), item['str'])
                         if x != '']
            for fragment in fragments:
                frag_ext, speech_id = self.separate_speech_struct_from_tag(speech_segment, fragment)
                if not speech_id:
                    speech_id = last_speech_id
                else:
                    last_speech_id = speech_id
                newline_item = {
                    'str': frag_ext,
                    'class': item['class']
                }
                if frag_ext.startswith(fragment_separator):
                    newline_item['open_link'] = {'speech_path': speech_id}
                elif frag_ext.endswith('</%s>' % speech_struct_str):
                    newline_item['close_link'] = {'speech_path': speech_id}
                newline.append(newline_item)
                last_fragment = newline_item
        # we have to treat specific situations related to the end of the
        # concordance line
        if (last_fragment is not None and
                re.search('^<%s(>|[^>]+>)$' % speech_struct_str, last_fragment['str']) and
                column == 'right'):
            del(last_fragment['open_link'])
        if filter_speech_tag:
            self.remove_tag_from_line(newline, speech_struct_str)
        return newline, last_speech_id

    @staticmethod
    def non1hitlen(hitlen):
        return '' if hitlen == 1 else '%i' % hitlen

    @staticmethod
    def isengword(strclass):
        # return bidirectional(word[0]) in ('L', 'LRE', 'LRO')
        return 'ltr' in strclass['class'].split()

    @staticmethod
    def update_right_to_left(leftwords, rightwords):
        """
        change order for "English" context of "English" keywords
        """
        # preceding words
        nprev = len(leftwords) - 1
        while nprev >= 0 and Kwic.isengword(leftwords[nprev]):
            nprev -= 1
        if nprev == -1:
            # move whole context
            moveleft = leftwords
            leftwords = []
        else:
            moveleft = leftwords[nprev + 1:]
            del leftwords[nprev + 1:]

        # following words
        nfollow = 0
        while (nfollow < len(rightwords)
               and Kwic.isengword(rightwords[nfollow])):
            nfollow += 1
        moveright = rightwords[:nfollow]
        del rightwords[:nfollow]
        leftwords = leftwords + moveright
        rightwords = moveleft + rightwords
        return leftwords, rightwords

    def speech_segment_has_audio(self, s):
        return s and s[1]

    def postproc_text_chunk(self, tokens, corpname):
        prev = {}
        ans = []
        # This is mostly because of parallel corpora with different postattrs sets.
        # In such case, it can happen that one corpus has no other attributes avail. besides
        # the 'word' - then Manatee skips the chunk with 'class==attr' and we have to
        # insert it manually to keep all the tokens structurally same.
        has_no_attrs = (
            len([x for x in self.all_corp_merged_posattrs[corpname][1:] if x[1]]) == 0
        )
        for item in tokens:
            if item.get('class') == 'attr':
                # there is always one leading `attr_delimiter`
                attr_delimiter = item['str'][0]
                # a list is used for future compatibility
                tmp = item['str'][1:].split(attr_delimiter)
                curr_attr_idx = 0
                full_list = []
                for attr, avail in self.all_corp_merged_posattrs[corpname][1:]:
                    if avail:
                        full_list.append(tmp[curr_attr_idx] if tmp[curr_attr_idx] else '-')
                        curr_attr_idx += 1
                    else:
                        full_list.append('-')
                prev['posattrs'] = full_list
            elif has_no_attrs:
                item['posattrs'] = [
                    "--" for _ in self.all_corp_merged_posattrs[corpname][1:]
                ]
                ans.append(item)
            elif item.get('class') == 'col0 coll':  # aligned lang without query
                item['posattrs'] = [
                    "-" for _ in self.all_corp_merged_posattrs[corpname][1:]
                ]
                ans.append(item)
            else:
                ans.append(item)
            prev = item
        return ans

    def _create_kwiclines(self, args: KwicLinesArgs, structs: str):
        """
        Create a source of KWIC lines (an object with Manatee's KWICLines interface:
        nextline, get_left, get_kwic, get_right, get_pos, get_kwiclen, get_ctxbeg,
        get_linegroup, get_ref_list)
        """
        if isinstance(self.conc, InitialConc):
            return EmptyKWiclines()
        return manatee.KWICLines(
            self.conc.corp(), self.conc.RS(True, args.fromline, args.toline), args.leftctx, args.rightctx,
            args.attrs, args.ctxattrs, structs, args.refs)

    def kwiclines(self, args: KwicLinesArgs, corpname: str):
        """
        Generates list of 'kwic' (= keyword in context) lines according to
        the provided Concordance object and additional parameters (like
        page number, width of the left and right context etc.).

        arguments:
        args -- a KwicLinesArgs instance

        returns:
        a dictionary containing all the required line data (left context, kwic, right context,...)
        """
        # add structures needed to render speech playback information
        all_structs = args.structs
        if self.speech_segment_has_audio(args.speech_segment):
            speech_struct_attr_name = '.'.join(args.speech_segment)
            speech_struct_attr = self.corpus.get_attr(speech_struct_attr_name)
            if speech_struct_attr_name not in args.structs:
                all_structs += ',' + speech_struct_attr_name
        else:
            speech_struct_attr_name = ''
            speech_struct_attr = None
        lines = []
        if args.righttoleft:
            rightlabel, leftlabel = 'Left', 'Right'
            args.structs += ',ltr'
            # from unicodedata import bidirectional
        else:
            leftlabel, rightlabel = 'Left', 'Right'
        # self.conc.corp() must be used here instead of self.corpus
        # because in case of parallel corpora these two are different and only the latter one is correct
        kl = self._create_kwiclines(args, all_structs)
        labelmap = args.labelmap.copy()
        labelmap['_'] = '_'
        maxleftsize = 0
        maxrightsize = 0
        filter_out_speech_tag = (
            args.speech_segment and args.speech_segment[0] not in args.structs and
            speech_struct_attr_name in all_structs)
        i = args.fromline

        while kl.nextline():
            linegroup = kl.get_linegroup()
            if not linegroup:  # manatee returns 0 in case of no group (but None will work too here)
                linegroup = -1  # client-side uses -1 as "no group"
            if self.speech_segment_has_audio(args.speech_segment):
                leftmost_speech_id = speech_struct_attr.pos2str(kl.get_ctxbeg())
            else:
                leftmost_speech_id = None
            leftwords, last_left_speech_id = self.update_speech_boundaries(
                args.speech_segment, tokens2strclass(kl.get_left()), 'left', filter_out_speech_tag, leftmost_speech_id)
            kwicwords, last_left_speech_id = self.update_speech_boundaries(
                args.speech_segment, tokens2strclass(kl.get_kwic()), 'kwic', filter_out_speech_tag, last_left_speech_id)
            rightwords = self.update_speech_boundaries(
                args.speech_segment, tokens2strclass(
                    kl.get_right()), 'right', filter_out_speech_tag,
                last_left_speech_id)[0]

            ml_positions = {'left': [], 'kwic': [], 'right': []}
            try:
                position_filter = args.ml_position_filters[corpname]
            except KeyError:
                pass
            else:
                for side, data in [('left', kl.get_left()), ('kwic', kl.get_kwic()), ('right', kl.get_right())]:
                    pos_list = []
                    index = 0
                    for str_token, _ in pair(data):
                        for word in str_token.strip().split():
                            if ml_filter_test(word, position_filter):
                                pos_list.append(index)
                            index += 1
                    ml_positions[side] = pos_list

            leftwords = self.postproc_text_chunk(leftwords, corpname)
            kwicwords = self.postproc_text_chunk(kwicwords, corpname)
            rightwords = self.postproc_text_chunk(rightwords, corpname)

            if args.righttoleft and Kwic.isengword(kwicwords[0]):
                leftwords, rightwords = Kwic.update_right_to_left(leftwords, rightwords)

            leftsize = 0
            for w in leftwords:
                if not w['class'] == 'strc':
                    leftsize += len(w['str']) + 1
            if leftsize > maxleftsize:
                maxleftsize = leftsize

            rightsize = 0
            for w in rightwords:
                if not w['class'] == 'strc':
                    rightsize += len(w['str']) + 1
            if rightsize > maxrightsize:
                maxrightsize = rightsize
            line_data = dict(
                toknum=kl.get_pos(),
                hitlen=Kwic.non1hitlen(kl.get_kwiclen()),
                kwiclen=kl.get_kwiclen(),
                ref=[s for s in kl.get_ref_list()],
                Kwic=kwicwords,
                linegroup=linegroup,
                leftsize=leftsize,
                rightsize=rightsize,
                linenum=i)
            line_data[leftlabel] = leftwords
            line_data[rightlabel] = rightwords
            line_data['ml_positions'] = ml_positions
            lines.append(line_data)
            i += 1
        for line in lines:
            line['leftspace'] = ' ' * (maxleftsize - line['leftsize'])
            line['rightspace'] = ' ' * (maxrightsize - line['rightsize'])
        return lines

    async def get_sort_idx(self, q=(), pagesize=20):
        """
        In case sorting is active this method generates shortcuts to pages where new
        first letter of sorted keys (it can be 'left', 'kwic', 'right') starts.

        arguments:
        q -- a query (as a list)
        pagesize -- number of items per page

        returns:
        a list of dicts with following structure (example):
            [{'page': 1, 'label': u'a'}, {'page': 1, 'label': u'A'}, {'page': 2, 'label': u'b'},...]
        """
        crit = ''
        for qq in q:
            if qq.startswith('s') and not qq.startswith('s*'):
                crit = qq[1:]
        if not crit:
            return []
        vals = manatee.StrVector()
        idx = manatee.IntVector()
        if '.' in crit.split('/')[0]:
            just_letters = False
        else:
            just_letters = True
        self.conc.sort_idx(crit, vals, idx, just_letters)
        out = [(v, pos / pagesize + 1) for v, pos in zip(vals, idx)]
        if just_letters:
            result = []
            keys = []
            for v, p in out:
                if not v[0] in keys:
                    result.append((v[0], p))
                    keys.append(v[0])
            out = result

        ans = []
        for v, p in out:
            try:
                ans.append({'page': p, 'label': v})
            except UnicodeDecodeError:
                # Without manatee.set_encoding, manatee appears to produce
                # few extra undecodable items. Ignoring them produces
                # the same result as in case of official Bonito app.
                pass
        return ans

    async def get_groups_first_line(self):
        if not isinstance(self.conc, InitialConc):
            kl = manatee.KWICLines(
                self.conc.corp(),
                r=self.conc.RS(True, 0, int(self.conc.size())),
                left='0', right='0',
                kwica='', ctxa='',
                struca='', refa='',
            )
            i = 0
            while kl.nextline():
                i = i + 1
                if kl.get_linegroup():
                    return i

        return None
