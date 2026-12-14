# Copyright (c) 2003-2009  Pavel Rychly
# Copyright (c) 2013 Charles University, Faculty of Arts,
#                    Department of Linguistics
# Copyright (c) 2013 Tomas Machalek <tomas.machalek@gmail.com>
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

from dataclasses import dataclass
from dataclasses_json import dataclass_json
from typing import Any, Dict, List

from action.argmapping.action import IntOpt, StrOpt


@dataclass_json
@dataclass
class FreqItem:
    Word: List[Dict[str, Any]]
    freq: int
    norm: int
    rel: float


@dataclass_json
@dataclass
class FreqData:
    Head: List[Dict[str, Any]]
    Size: int   # we need this as Items contain only the current page
    SkippedEmpty: bool
    NoRelSorting: bool
    Items: List[FreqItem]


@dataclass
class MLFreqArgs:

    ml1attr: StrOpt = 'word'
    ml1ctx: StrOpt = '0'
    ml1pos: IntOpt = 1
    ml1fcode: StrOpt = 'rc'
    ml1icase: StrOpt = ''

    ml2attr: StrOpt = 'word'
    ml2ctx: StrOpt = '0'
    ml2pos: IntOpt = 1
    ml2fcode: StrOpt = 'rc'
    ml2icase: StrOpt = ''

    ml3attr: StrOpt = 'word'
    ml3ctx: StrOpt = '0'
    ml3pos: IntOpt = 1
    ml3fcode: StrOpt = 'rc'
    ml3icase: StrOpt = ''

    ml4attr: StrOpt = 'word'
    ml4ctx: StrOpt = '0'
    ml4pos: IntOpt = 1
    ml4fcode: StrOpt = 'rc'
    ml4icase: StrOpt = ''

    ml5attr: StrOpt = 'word'
    ml5ctx: StrOpt = '0'
    ml5pos: IntOpt = 1
    ml5fcode: StrOpt = 'rc'
    ml5icase: StrOpt = ''


def one_level_crit(prefix: str, attr: str, ctx: str, pos: int, fcode: str, icase: str, bward: str = '',
                   empty: str = ''):
    fromcode = {'lc': '<0', 'rc': '>0', 'kl': '<0', 'kr': '>0'}
    attrpart = f'{prefix}{attr}/{icase}{bward}{empty} '
    if not ctx:
        ctx = '{}{}'.format(pos, fromcode.get(fcode, '0'))
    if '~' in ctx and '.' in attr:
        ctx = ctx.split('~')[0]
    return attrpart + ctx


def multi_level_crit(freqlevel: int, args: MLFreqArgs) -> str:
    """
    kwargs are: ml{i}attr, ml{i}ctx, ml{i}pos, ml{i}fcode, ml{i}icase
    """
    return ' '.join(
        one_level_crit(
            '',
            getattr(args, f'ml{i}attr', 'word'),
            getattr(args, f'ml{i}ctx', '0'),
            getattr(args, f'ml{i}pos', 1),
            getattr(args, f'ml{i}fcode', 'rc'),
            getattr(args, f'ml{i}icase', ''),
            'e'
        ) for i in range(1, freqlevel + 1)
    )


@dataclass_json
@dataclass
class FreqDispersionBin:
    """
    A bin of concordance hits dispersion (positions are in percents of the corpus size)
    """
    start: float
    position: float
    end: float
    freq: int


def dispersion_bins(conc_begs: List[int], conc_size: int) -> List[FreqDispersionBin]:
    """
    Create dispersion bins out of Manatee's Concordance::distribution "beginnings"
    (for each bin, an index of the first concordance line located in the bin, 0 means none)
    """
    abs_freq = []
    last_valid_item = None
    for beg in reversed(conc_begs):
        # if beg is 0, it means there are no concordances in the bin
        if beg > 0:
            if last_valid_item is None:
                abs_freq.append(int(conc_size) - beg)
            else:
                # `last_valid_item - beg` is number of concordances
                # between beginnig of last non empty bin and the beginning of current bin
                # (for cycle is going backwards)
                abs_freq.append(last_valid_item - beg)
            last_valid_item = beg
        else:
            abs_freq.append(0)
    return [
        FreqDispersionBin(
            100 * i / len(conc_begs),
            100 * (i + 0.5) / len(conc_begs),
            100 * (i + 1) / len(conc_begs),
            freq,
        ) for i, freq in enumerate(reversed(abs_freq))
    ]
