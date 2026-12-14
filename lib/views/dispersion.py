# Copyright (c) 2012 Charles University, Faculty of Arts,
#                    Department of Linguistics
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

from typing import List

from action.argmapping.analytics import (
    CollFormArgs, CTFreqFormArgs, FreqFormArgs)
from action.control import http_action
from action.errors import ImmediateRedirectException, UserReadableException
from action.krequest import KRequest
from action.model.concordance import ConcActionModel
from action.response import KResponse
from conclib.errors import ConcNotFoundException
from conclib.freq import FreqDispersionBin
from main_menu import MainMenu
from sanic import Blueprint

bp = Blueprint('dispersion', url_prefix='dispersion')


@bp.route('/ajax_get_freq_dispersion')
@http_action(action_model=ConcActionModel, return_type='json')
async def ajax_get_freq_dispersion(amodel: ConcActionModel, req: KRequest, resp: KResponse) -> List[FreqDispersionBin]:
    conc = await amodel.search_backend.conc.require_existing_conc(amodel.corp, amodel.args.q, amodel.args.cutoff)
    resolution = int(req.args.get('resolution', 100))
    if 0 < resolution <= 1000:
        amodel.search_backend.require('dispersion')
        return await amodel.search_backend.freqs.dispersion(conc, resolution)
    raise UserReadableException('Invalid dispersion resolution. Acceptable values [1, 1000].')


@bp.route('/index')
@http_action(action_model=ConcActionModel, page_model='dispersion', template='dispersion.html')
async def index(amodel: ConcActionModel, req: KRequest, response: KResponse):
    amodel.disabled_menu_items = (
        MainMenu.CONCORDANCE('query-save-as'),
        MainMenu.VIEW('kwic-sent-switch'),
        MainMenu.CONCORDANCE('query-overview'))

    try:
        conc = await amodel.search_backend.conc.require_existing_conc(amodel.corp, amodel.args.q, amodel.args.cutoff)
    except ConcNotFoundException:
        args = list(req.args.items()) + [('next', 'dispersion')]
        raise ImmediateRedirectException(req.create_url('restore_conc', args))

    resolution = int(req.args.get('resolution', 100))
    if resolution > 1000:
        resolution = 1000
    elif resolution < 1:
        resolution = 1

    result = {
        'coll_form_args': CollFormArgs().update(amodel.args).to_dict(),
        'freq_form_args': FreqFormArgs().update(amodel.args).to_dict(),
        'ctfreq_form_args': CTFreqFormArgs().update(amodel.args).to_dict(),
        'text_types_data': await amodel.tt.export_with_norms(ret_nums=True),
        'dispersion_resolution': resolution,
        'initial_data': await amodel.search_backend.freqs.dispersion(conc, resolution),
    }
    await amodel.export_query_forms(result)
    return result
