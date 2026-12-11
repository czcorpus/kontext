# Copyright (c) 2003-2014  Pavel Rychly, Vojtech Kovar, Milos Jakubicek, Milos Husak, Vit Baisa
# Copyright (c) 2014 Charles University, Faculty of Arts,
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

import logging
import os
import re
from sys import stderr
from typing import Any, Dict, List, Tuple

import l10n
import manatee
from conclib.abstract import AbstractConcordance
from conclib.freq import FreqData, FreqItem
from corplib.corpus import AbstractKCorpus
from kwiclib.common import lngrp_sortcrit
from strings import escape_attr_val

from .errors import (
    ConcordanceException, ConcNotFoundException, EmptyParallelCorporaIntersection, UnknownConcordanceAction)


def get_conc_labelmap(infopath):
    labels = {}
    try:
        from xml.etree.ElementTree import parse
        annoti = parse(infopath)
        for e in annoti.find('labels'):
            labels[e.find('n').text] = e.find('lab').text
    except IOError as err:
        print('get_conc_labelmap: %s' % err, file=stderr)
        pass
    return labels


def get_stored_conc(corp, concname, conc_dir):
    conc_dir = os.path.join(conc_dir, corp.corpname)
    if not os.path.isdir(conc_dir):
        os.makedirs(conc_dir)
    cpath = os.path.join(conc_dir, concname)
    conc = PyConc(corp, 'l', cpath + '.conc')
    conc.labelmap = get_conc_labelmap(cpath + '.info')
    return conc


def lngrp_sortstr(lab, separator='.'):
    # TODO: purpose not analyzed (command_g?)
    f = {'n': 'n%03g', 'c': 'c%s', 'x': '%s'}
    return '|'.join([f[c] % s for c, s in lngrp_sortcrit(lab, separator)])


def _extract_file_acc_err(ex):
    msg = str(ex)
    if not msg:
        return f'failed with error {ex.__class__.__name__}'
    srch = re.match(r'FileAccessError\s*\(([^)]+)\) in', msg)
    if srch:
        file_path = srch.group(1)
        if os.path.exists(os.path.dirname(file_path)):
            return f'failed to access index/cache file {os.path.splitext(os.path.basename(file_path))[0]}'
    return msg


class PyConc(AbstractConcordance):
    """
    PyConc is a Manatee-based concordance. It wraps (rather than extends)
    manatee.Concordance so the rest of KonText can work with a concordance
    via the engine-independent AbstractConcordance interface.

    Methods of manatee.Concordance KonText needs are delegated explicitly.
    The wrapped instance is available via unwrap() for Manatee-specific code
    (KWICLines, CollocItems, create_subcorpus,...).
    """

    selected_grps: List[int] = []

    def __init__(
            self,
            corp: AbstractKCorpus,
            action,
            params,
            sample_size=0,
            full_size=-1,
            orig_corp=None):
        """
        Load or create a concordance.

        Args:
            corp: a corpus object
            action: single letter code of the operation (q, a, l, s)
            params: params play different roles based on the way how
                the concordance is created (for loaded conc, it is
                the path, for query-based conc, it is the query)
            sample_size:
            full_size:
            orig_corp: in case aligned corpora and main corp switching is involved
        """
        self.pycorp = corp
        self.corpname = corp.get_conffile()
        self._orig_corp = orig_corp or self.pycorp
        self.corpus_encoding = corp.get_conf('ENCODING')
        self._conc_file = None
        try:
            if action == 'q':
                self._conc = manatee.Concordance(corp.unwrap(), params, sample_size, full_size)
            elif action == 'a':
                # query with a default attribute
                default_attr, query = params.split(',', 1)
                corp.set_default_attr(default_attr)
                self._conc = manatee.Concordance(corp.unwrap(), query, sample_size, full_size)
            elif action == 'l':
                # load from a file
                self._conc_file = params
                self._conc = manatee.Concordance(corp.unwrap(), self._conc_file)
            elif action == 's':
                # stored in _conc_dir
                self._conc_file = os.path.join(
                    self.pycorp._conc_dir, corp.corpname, params + '.conc')
                self._conc = manatee.Concordance(corp.unwrap(), self._conc_file)
            else:
                raise UnknownConcordanceAction(f'Unknown concordance action: {action}')
        except UnicodeEncodeError:
            raise ConcordanceException(
                'Character encoding of this corpus ({0}) does not support one or more characters in the query.'
                .format(self.corpus_encoding))
        except manatee.FileAccessError as ex:
            if action == 'l':
                raise ConcNotFoundException(
                    getattr(ex, 'message', f'failed to load concordance: {_extract_file_acc_err(ex)}'))
            else:
                raise ConcordanceException(
                    getattr(ex, 'message', f'failed to create concordance: {_extract_file_acc_err(ex)}'))

    def unwrap(self) -> manatee.Concordance:
        """
        Return the wrapped manatee.Concordance instance. Use only in
        Manatee-specific code.
        """
        return self._conc

    @property
    def orig_corp(self) -> AbstractKCorpus:
        return self._orig_corp

    def get_conc_file(self):
        return self._conc_file

    # ------------ delegated manatee.Concordance methods -------------

    def size(self) -> int:
        return self._conc.size()

    def fullsize(self) -> int:
        return self._conc.fullsize()

    def finished(self) -> bool:
        return self._conc.finished()

    def sync(self):
        return self._conc.sync()

    def save(self, *args):
        return self._conc.save(*args)

    def corp(self) -> manatee.Corpus:
        """
        Return the actual (raw) Manatee corpus of the concordance. In case of aligned
        corpora, this may differ from orig_corp (see switch_aligned)
        """
        return self._conc.corp()

    def RS(self, *args):
        return self._conc.RS(*args)

    def get_aligned(self, corps_with_colls):
        return self._conc.get_aligned(corps_with_colls)

    def switch_aligned(self, corpname: str):
        return self._conc.switch_aligned(corpname)

    def add_aligned(self, corpname: str):
        return self._conc.add_aligned(corpname)

    def filter_aligned(self, corpname: str):
        return self._conc.filter_aligned(corpname)

    def sort_idx(self, crit, vals, idx, just_letters):
        return self._conc.sort_idx(crit, vals, idx, just_letters)

    def sort(self, crit, *args):
        return self._conc.sort(crit, *args)

    def linegroup_sort(self, ids, strs):
        return self._conc.linegroup_sort(ids, strs)

    def set_linegroup_at_pos(self, pos, group):
        return self._conc.set_linegroup_at_pos(pos, group)

    def set_linegroup_from_conc(self, conc: 'PyConc'):
        return self._conc.set_linegroup_from_conc(conc.unwrap())

    def get_linegroup_stat(self, ids, freqs):
        return self._conc.get_linegroup_stat(ids, freqs)

    def delete_linegroups(self, groups, invert):
        return self._conc.delete_linegroups(groups, invert)

    def delete_lines(self, options):
        return self._conc.delete_lines(options)

    def delete_subparts(self):
        return self._conc.delete_subparts()

    def delete_struct_repeats(self, struct):
        return self._conc.delete_struct_repeats(struct)

    def delete_pnfilter(self, collnum, ispositive):
        return self._conc.delete_pnfilter(collnum, ispositive)

    def shuffle(self):
        return self._conc.shuffle()

    def reduce_lines(self, options):
        return self._conc.reduce_lines(options)

    def swap_kwic_coll(self, collnum):
        return self._conc.swap_kwic_coll(collnum)

    def numofcolls(self) -> int:
        return self._conc.numofcolls()

    def set_collocation(self, *args):
        return self._conc.set_collocation(*args)

    def distribution(self, values, begs, amplitude):
        return self._conc.distribution(values, begs, amplitude)

    # ------------ KonText-specific operations ------------------------

    def exec_command(self, name, options):
        fn = getattr(self, 'command_{0}'.format(name), None)
        if fn is not None:
            try:
                return fn(options)
            except ValueError as ex:
                raise ValueError('Invalid arguments for PyConc command {0}: {1} (original error: {2})'
                                 .format(name, options, ex))
        else:
            raise ValueError('Unknown PyConc command: {0}'.format(name))

    def command_g(self, options):
        """
        sort according to linegroups
        """
        annot = get_stored_conc(self.pycorp, options, self.pycorp._conc_dir)
        self.set_linegroup_from_conc(annot)
        lmap = annot.labelmap
        lmap[0] = None
        ids = manatee.IntVector(list(map(int, list(lmap.keys()))))
        strs = manatee.StrVector(list(map(lngrp_sortstr, list(lmap.values()))))
        self.linegroup_sort(ids, strs)

    def command_s(self, options):
        if options[0] == '*':
            raise NotImplementedError('GDEX related operations are not supported in KonText')
        else:
            self.sort(options)

    def command_a(self, options):
        annotname, options = options.split(' ', 1)
        annot = get_stored_conc(self.pycorp, annotname, self.pycorp._conc_dir)
        self.set_linegroup_from_conc(annot)
        if options[0] == '-':
            self.delete_linegroups(options[1:], True)
        else:
            self.delete_linegroups(options, False)

    def command_d(self, options):
        self.delete_lines(options)

    def command_D(self, options):
        self.delete_subparts()

    def command_F(self, options):
        self.delete_struct_repeats(options)

    def command_f(self, options):
        self.shuffle()

    def command_r(self, options):
        self.reduce_lines(options)

    def command_x(self, options):
        if options[0] == '-':
            self.switch_aligned(self.orig_corp.get_conffile())
            try:
                self.add_aligned(options[1:])
            except RuntimeError as e:
                logging.getLogger(__name__).warning('Failed to add aligned corpus: %s' % e)
                raise EmptyParallelCorporaIntersection(
                    'No alignment available for the selected languages')
            self.switch_aligned(options[1:])
            self.corpname = options[1:]
        else:
            self.swap_kwic_coll(int(options))

    def command_X(self, options):
        self.add_aligned(options)
        self.filter_aligned(options)

    def command_n(self, options):
        self.pn_filter(options, 0)

    def command_p(self, options):
        self.pn_filter(options, 1)

    def command_N(self, options):
        self.pn_filter(options, 0, True)

    def command_P(self, options):
        self.pn_filter(options, 1, True)

    def pn_filter(self, options, ispositive, excludekwic=False):
        lctx, rctx, rank, query = options.split(None, 3)
        collnum = self.numofcolls() + 1
        self.set_collocation(collnum, query + ';', lctx, rctx, int(rank),
                             excludekwic)
        self.delete_pnfilter(collnum, ispositive)

    def get_attr_values_sizes(self, full_attr_name):
        """
        Returns all values of provided structural attribute and their corresponding
        sizes in positions.

        arguments:
        full_attr_name -- fully qualified structural attribute name (e.g. "opus.srclang",
                          "doc.id" etc.). Method allows this name to be suffixed if this
                          suffix starts with at least one whitespace. In such case the suffix
                          is ignored.

        returns:
        a dictionary (key = "structural attribute value" and value = "size in positions")
        """
        full_attr_name = re.split(r'\s+', full_attr_name)[0]
        struct_name, attr_name = full_attr_name.split('.')
        struct = self.pycorp.get_struct(struct_name)
        attr = struct.get_attr(attr_name)
        normvals = dict([(struct.beg(
            i), struct.end(i) - struct.beg(i)) for i in range(struct.size())])
        ans = {}
        for i in range(attr.id_range()):
            value = attr.id2str(i)
            valid = attr.str2id(value)
            r = self.pycorp.filter_query(struct.attr_val(attr_name, valid))
            cnt = 0
            while not r.end():
                cnt += normvals[r.peek_beg()]
                r.next()
            ans[value] = cnt
        return ans

    def compute_ARF(self):
        """
        Calculate ARF. Here we override the method to prevent
        crazy negative numbers returned by Manatee in case
        of aligned corpora with empty secondary query and
        selected "include empty" option.
        """
        return max(self._conc.compute_ARF(), 0)

    def xfreq_dist(
            self, crit: str, limit: int = 1, sortkey: str = 'freq', rel_mode: int = 0,
            collator_locale: str = 'en_US') -> FreqData:
        """
        Calculates data (including data for visual output) of a frequency distribution
        specified by the 'crit' parameter

        arguments:
        crit -- specified criteria (CQL)
        limit -- str type!, minimal frequency accepted, this value is exclusive! (i.e. accepted
                 values must be greater than the limit); it can be also 0
        sortkey -- a key according to which the distribution will be sorted
        rel_mode -- {0, 1} (0 for structural attrs. , 1 for positional ones ??)
        """

        def label(attr):
            if '/' in attr:
                attr = attr[:attr.index('/')]
            lab = self.pycorp.get_conf(attr + '.LABEL')
            return lab if lab else attr

        def export_word(wrd):
            return [{'n': '  '.join(n.split('\v'))} for n in wrd.split('\t')]

        def test_word_empty(wrd):
            return len(wrd) == 1 and (wrd[0]['n'] == '' or wrd[0]['n'] == '===NONE===')

        words = manatee.StrVector()
        freqs = manatee.NumVector()
        norms = manatee.NumVector()
        self.pycorp.freq_dist(self.RS(), crit, limit, words, freqs, norms)
        if len(freqs) == 0:
            return FreqData(Head=[], Items=[], SkippedEmpty=False, NoRelSorting=True, Size=0)

        # for structural attrs, we intentionally rewrite norms as filled in by Corpus.freq_dist()
        # because of "hard to explain" metrics they lead to
        if rel_mode == 0:
            norms2_dict = self.get_attr_values_sizes(crit)
            norms = [norms2_dict.get(x, 0) for x in words]
        # For positional attrs, the norm is the size of the actual corpus/subcorpus. Please note that
        # for an "ad hoc" (or unnamed) subcorpus, this may be misleading as we still calculate against orig. corpus
        else:
            norms = [self.pycorp.search_size for _ in words]

        attrs = crit.split()
        head: List[Dict[str, Any]] = [dict(n=label(attrs[x]), s=x / 2)
                                      for x in range(0, len(attrs), 2)]
        head.append(dict(n='Freq', s='freq', title='Frequency'))
        has_empty_item = False
        head.append(dict(
            n='i.p.m.',
            title='instances per million positions (refers to the respective category)',
            s='rel'))

        lines: List[FreqItem] = []
        for w, f, nf in zip(words, freqs, norms):
            word = export_word(w)
            if test_word_empty(word):
                has_empty_item = True
                continue
            if nf == 0:
                logging.getLogger(__name__).warning(
                    f'ipm calculation problem: zero base set size (corpus: {self.corpname}, word: {w}, f: {f})')
                continue
            lines.append(FreqItem(
                Word=word,
                freq=f,
                norm=nf,
                rel=round(f / nf * 1e6, 3)))
        if limit == 0 and '.' in attrs[0]:
            attr = self.pycorp.get_attr(attrs[0])
            all_vals = [attr.id2str(i) for i in range(attr.id_range())]
            used_vals = [line.Word[0]['n'] for line in lines]
            for v in all_vals:
                if v in used_vals:
                    continue
                lines.append(FreqItem(
                    Word=[{'n': v}],
                    freq=0,
                    rel=0,
                    norm=0
                ))

        try:
            int_sortkey = int(sortkey)
        except ValueError:
            int_sortkey = None

        if int_sortkey is not None and 0 <= int_sortkey < len(lines[0].Word):
            lines = l10n.sort(lines, loc=collator_locale, key=lambda v: v.Word[int_sortkey]['n'])
        else:
            if sortkey not in ('freq', 'rel'):
                sortkey = 'freq'
            lines = sorted(lines, key=lambda v: getattr(v, sortkey), reverse=True)
        return FreqData(Head=head, Items=lines, SkippedEmpty=has_empty_item, NoRelSorting=bool(rel_mode), Size=len(lines))

    def xdistribution(self, xrange: List[int], amplitude: int) -> Tuple[List[int], List[int]]:
        begs = manatee.IntVector(xrange)
        values = manatee.IntVector(xrange)
        self.distribution(values, begs, amplitude)
        return begs, values

    def collocs(self, cattr='-', csortfn='m', cbgrfns='mt', cfromw=-5, ctow=5, cminfreq=5, cminbgr=3, max_lines=0):
        statdesc = {'t': 'T-score',
                    'm': 'MI',
                    '3': 'MI3',
                    'l': 'log likelihood',
                    's': 'min. sensitivity',
                    'p': 'MI.log_f',
                    'r': 'relative freq. [%]',
                    'f': 'absolute freq.',
                    'd': 'logDice'
                    }
        items = []
        colls = manatee.CollocItems(self._conc, cattr, csortfn, cminfreq, cminbgr,
                                    cfromw, ctow, max_lines)
        qfilter = '%%s%i %i 1 [%s="%%s"]' % (cfromw, ctow, cattr)
        i = 0
        while not colls.eos():
            if 0 < max_lines < i:
                break
            items.append(dict(
                str=colls.get_item(),
                freq=colls.get_cnt(),
                Stats=[{'s': '%.3f' % colls.get_bgr(s)} for s in cbgrfns],
                pfilter=qfilter % ('P', escape_attr_val(colls.get_item())),
                nfilter=qfilter % ('N', escape_attr_val(colls.get_item()))
            ))
            colls.next()
            i += 1

        head = [{'n': ''}, {'n': 'Freq', 's': 'f'}] + \
            [{'n': statdesc.get(s, s), 's': s} for s in cbgrfns]
        return dict(Head=head, Items=items)

    def linegroup_info_select(self, selected_count=5):
        """
        TODO: no direct call found for this
        """
        ids = manatee.IntVector()
        freqs = manatee.IntVector()
        self.get_linegroup_stat(ids, freqs)
        grps = [(f, i) for f, i in zip(freqs, ids) if i]
        grps.sort()
        grps = [i for f, i in grps[-5:]]
        grps.sort()
        self.selected_grps = [0] + grps
        return self.selected_grps

    def linegroup_info_subset(self, conc):
        """
        TODO: no direct call found for this
        """
        # conc = manatee.Concordance (fstream)
        conc.sync()
        conc.set_linegroup_from_conc(self._conc)
        if not conc.size():
            return 0, 0, [0] * (len(self.selected_grps) + 1)
        ids = manatee.IntVector()
        freqs = manatee.IntVector()
        conc.get_linegroup_stat(ids, freqs)
        info = dict(list(zip(ids, freqs)))
        if not info:
            # no annotation
            return 0, 0, [0] * (len(self.selected_grps) + 1)
        hist = [info.get(i, 0) for i in self.selected_grps]
        hist.append(conc.size() - sum(hist))
        cnt, maxid = max(list(zip(freqs, ids)))
        return maxid, (cnt / float(conc.size())), hist
