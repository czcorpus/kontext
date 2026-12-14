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
KWIC lines of concordances calculated by MQuery (including aligned corpora).

MQuery's kwiclines format is the same as Pando's kwic_view so the FQS KWIC adapter
is reused. Lines of aligned corpora are fetched in advance (the same way
as the main lines) and then processed by the common kwiclib code.
"""

from typing import Dict, List

from kwiclib import Kwic, KwicPageArgs, aligned_only_view_args
from kwiclib.common import KwicPageData

from ..fqs.kwic import FqsKwic


class MQueryKwic(FqsKwic):

    def __init__(self, corpus, conc, all_corp_merged_posattrs, service):
        super().__init__(corpus, conc, all_corp_merged_posattrs, service)
        self._in_conc: List[str] = []
        self._aligned_prefetched: Dict[str, List[dict]] = {}

    async def kwicpage(self, args: KwicPageArgs) -> KwicPageData:
        line_args = args.create_kwicline_args()
        if line_args.speech_segment and self.speech_segment_has_audio(line_args.speech_segment):
            line_args.speech_segment = None  # TODO speech playback is not supported yet
        structs = line_args.structs + (',ltr' if line_args.righttoleft else '')
        # if the chain switches the main corpus (`x-`), the lines of the original corpus
        # are still shown in the first column (see the views calling conc.switch_aligned(corpname))
        self._prefetched, self._in_conc = await self._service.fetch_kwic_page_ext(
            self.conc, line_args.fromline, line_args.toline, self._kwic_view_spec(line_args, structs),
            aligned_corpus=self.corpus.corpname if self.conc.switches_corpus else None)
        # aligned corpora - the same arguments as used by Kwic.kwicpage and Kwic.add_aligns
        al_args = args.create_kwicline_args(speech_segment=None)
        self._aligned_prefetched = {}
        for al_corp in al_args.alignlist or []:
            al_corpname = al_corp.get_conffile()
            view_args = al_args if al_corpname in self._in_conc else aligned_only_view_args(al_args)
            self._aligned_prefetched[al_corpname], _ = await self._service.fetch_kwic_page_ext(
                self.conc, view_args.fromline, view_args.toline,
                self._kwic_view_spec(view_args, view_args.structs), aligned_corpus=al_corpname)
        if self.conc.finished() and not self.corpus.subcorpus_id:
            self.conc.set_arf(await self._service.fetch_arf(self.conc))
        return await Kwic.kwicpage(self, args)

    # aligned corpora are handled by the common code (FqsKwic does not support them)
    add_aligns = Kwic.add_aligns

    def _get_concordance_corpora(self) -> List[str]:
        # the same order as in Manatee's Concordance.get_aligned (the main corpus is the last one)
        return self._in_conc + [self.corpus.corpname]

    def _aligned_kwiclines(self, args, al_corpname, in_conc):
        self._prefetched = self._aligned_prefetched.get(al_corpname, [])
        return self.kwiclines(args, al_corpname)

    def _reset_aligned(self):
        pass
