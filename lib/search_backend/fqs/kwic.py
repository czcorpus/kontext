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
KWIC lines of Pando concordances. Pando's "kwic_view" provides lines
in the same raw format as Manatee's KWICLines (alternating strings
and classes), so KonText's line post-processing (kwiclib.Kwic) is reused
and only the source of the lines is replaced.
"""

from typing import TYPE_CHECKING, Any, Dict, List

from kwiclib import Kwic, KwicLinesArgs, KwicPageArgs
from kwiclib.common import KwicPageData

if TYPE_CHECKING:
    from .conc import FqsConcordance, FqsConcordanceService


class KwicViewLines:
    """
    An adapter providing Pando's kwic_view lines via Manatee's KWICLines interface
    """

    def __init__(self, lines: List[Dict[str, Any]]):
        self._lines = lines
        self._idx = -1

    def nextline(self) -> bool:
        self._idx += 1
        return self._idx < len(self._lines)

    @property
    def _curr(self) -> Dict[str, Any]:
        return self._lines[self._idx]

    def get_linegroup(self) -> int:
        return self._curr.get('linegroup', 0)

    def get_ctxbeg(self) -> int:
        return self._curr.get('ctxbeg', 0)

    def get_left(self) -> List[str]:
        return self._curr.get('left', [])

    def get_kwic(self) -> List[str]:
        return self._curr.get('kwic', [])

    def get_right(self) -> List[str]:
        return self._curr.get('right', [])

    def get_pos(self) -> int:
        return self._curr.get('pos', 0)

    def get_kwiclen(self) -> int:
        return self._curr.get('kwiclen', 1)

    def get_ref_list(self) -> List[str]:
        return self._curr.get('refs', [])


class FqsKwic(Kwic):

    def __init__(
            self, corpus, conc: 'FqsConcordance', all_corp_merged_posattrs,
            service: 'FqsConcordanceService'):
        super().__init__(corpus, conc, all_corp_merged_posattrs)
        self._service = service
        self._prefetched: List[Dict[str, Any]] = []

    @staticmethod
    def _kwic_view_spec(args: KwicLinesArgs, structs: str) -> Dict[str, Any]:
        return dict(
            left=args.leftctx, right=args.rightctx, attrs=args.attrs, ctxattrs=args.ctxattrs,
            structs=structs, refs=args.refs)

    async def kwicpage(self, args: KwicPageArgs) -> KwicPageData:
        line_args = args.create_kwicline_args()
        if line_args.speech_segment and self.speech_segment_has_audio(line_args.speech_segment):
            line_args.speech_segment = None  # TODO speech playback is not supported yet
        structs = line_args.structs + (',ltr' if line_args.righttoleft else '')
        self._prefetched = await self._service.fetch_kwic_page(
            self.conc, line_args.fromline, line_args.toline, self._kwic_view_spec(line_args, structs))
        if self.conc.finished() and not self.corpus.subcorpus_id:
            self.conc.set_arf(await self._service.fetch_arf(self.conc))
        return await super().kwicpage(args)

    def speech_segment_has_audio(self, s):
        return False

    def _create_kwiclines(self, args: KwicLinesArgs, structs: str):
        return KwicViewLines(self._prefetched)

    def add_aligns(self, result: KwicPageData, args: KwicLinesArgs):
        pass  # aligned corpora are not supported by the backend

    async def get_sort_idx(self, q=(), pagesize=20):
        return []

    async def get_groups_first_line(self):
        return None
