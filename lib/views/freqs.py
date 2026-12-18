# Copyright (c) 2013 Charles University, Faculty of Arts,
#                    Department of Linguistics
# Copyright (c) 2013 Tomas Machalek <tomas.machalek@gmail.com>
# Copyright(c) 2021 Martin Zimandl <martin.zimandl@gmail.com>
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


import asyncio
import logging
import re
import sys
import time
from collections import defaultdict
from dataclasses import dataclass, field
from typing import List, Tuple

import mailing
import plugins
import settings
from action.argmapping.action import IntOpt, ListStrOpt, StrOpt
from action.argmapping.analytics import (
    CollFormArgs, CTFreqFormArgs, FreqFormArgs)
from action.control import http_action
from action.errors import UserReadableException
from action.krequest import KRequest
from action.model.concordance import ConcActionModel
from action.model.user import UserActionModel
from action.response import KResponse
from bgcalc.freqs.types import Freq2DCalcArgs, FreqCalcArgs
from conclib.errors import ConcNotFoundException, ConcordanceQueryParamsError
from conclib.freq import MLFreqArgs, multi_level_crit
from main_menu import MainMenu
from sanic import Blueprint
from search_backend.query_lang import struct_attr_filter_query
from strings import escape_attr_val

bp = Blueprint('freqs')

# "unlimited" freqct result has still a hard limit to prevent bigger issues
CT_MAX_RESULT_SIZE_UNLIMITED = 1_000_000
CT_MAX_RESULT_SIZE_LIMITED = 1_000


@dataclass
class MLFreqRequestArgs(MLFreqArgs):
    flimit: IntOpt = 0
    freqlevel: IntOpt = 1
    freq_sort: StrOpt = ''


@dataclass
class GeneralFreqArgs:
    fcrit: List[str]
    fcrit_async: ListStrOpt = field(default_factory=list)
    flimit: IntOpt = 1
    alpha_level: StrOpt = '0.05'
    freq_sort: StrOpt = ''
    freq_type: StrOpt = ''
    format: StrOpt = ''


@bp.route('/freqs')
@http_action(
    action_model=ConcActionModel, page_model='freq', template='freqs.html', mapped_args=GeneralFreqArgs)
async def freqs(amodel: ConcActionModel, req: KRequest[GeneralFreqArgs], resp: KResponse):
    """
    Display a frequency list (tokens, text types) based on more low-level arguments. In case the
    function runs in HTML return mode, 'freq_type' must be specified so the client part is able
    to determine proper views.

    Alternatively, 'freqml', 'freqtt' actions can be used for more high-level access.
    """
    try:
        await amodel.search_backend.conc.require_existing_conc(amodel.corp, amodel.args.q, amodel.args.cutoff)
        ans = await _freqs(
            amodel,
            req,
            fcrit=req.mapped_args.fcrit, fcrit_async=req.mapped_args.fcrit_async, flimit=req.mapped_args.flimit,
            freq_sort=req.mapped_args.freq_sort)
        if req.mapped_args.freq_type not in ('tokens', 'text-types', '2-attribute') and req.mapped_args.format != 'json':
            raise UserReadableException(f'Unknown freq type {req.mapped_args.freq_type}', code=422)
        ans['freq_type'] = req.mapped_args.freq_type
        ans['alpha_level'] = req.mapped_args.alpha_level
        return ans
    except ConcNotFoundException:
        amodel.go_to_restore_conc('freqs')


@dataclass
class SharedFreqArgs:
    fcrit: str
    freq_type: str
    flimit: int
    alpha_level: str
    fdefault_view: str

    freq_sort: str
    # required by chart view
    fpagesize: IntOpt = 10
    chart_type: StrOpt = ''
    data_key: StrOpt = ''
    # required by table view
    fpage: IntOpt = 1


@bp.route('/shared_freqs')
@http_action(
    action_model=ConcActionModel, page_model='freq', template='freqs.html', mapped_args=SharedFreqArgs)
async def shared_freqs(amodel: ConcActionModel, req: KRequest[SharedFreqArgs], resp: KResponse):
    """
    Display a frequency list (tokens, text types) based on more low-level arguments. In case the
    function runs in HTML return mode, 'freq_type' must be specified so the client part is able
    to determine proper views.

    Alternatively, 'freqml', 'freqtt' actions can be used for more high-level access.
    """
    try:
        await amodel.search_backend.conc.require_existing_conc(amodel.corp, amodel.args.q, amodel.args.cutoff)
        ans = await _freqs(
            amodel,
            req,
            fcrit=(req.mapped_args.fcrit,), fcrit_async=(), flimit=req.mapped_args.flimit,
            freq_sort=req.mapped_args.freq_sort)
        ans['freq_type'] = req.mapped_args.freq_type
        ans['alpha_level'] = req.mapped_args.alpha_level
        ans['fdefault_view'] = req.mapped_args.fdefault_view
        if req.mapped_args.fdefault_view == 'charts':
            ans['forced_params'] = {
                req.mapped_args.fcrit: {
                    'freq_sort': req.mapped_args.freq_sort,
                    'type': req.mapped_args.chart_type,
                    'fpagesize': req.mapped_args.fpagesize,
                    'data_key': req.mapped_args.data_key,
                }
            }
        elif req.mapped_args.fdefault_view == 'tables':
            ans['forced_params'] = {
                req.mapped_args.fcrit: {
                    'freq_sort': req.mapped_args.freq_sort,
                    'fpage': req.mapped_args.fpage,
                }
            }
        return ans
    except ConcNotFoundException:
        amodel.go_to_restore_conc('shared_freqs')


async def _freqs(
        amodel: ConcActionModel,
        req: KRequest[GeneralFreqArgs],
        fcrit: Tuple[str, ...],
        fcrit_async: Tuple[str, ...],
        flimit: int,
        freq_sort: str):

    amodel.disabled_menu_items = (
        MainMenu.CONCORDANCE('query-save-as'),
        MainMenu.VIEW('kwic-sent-switch'),
        MainMenu.CONCORDANCE('query-overview'))

    def parse_fcrit(fcrit):
        attrs, marks, ranges = [], [], []
        for i, item in enumerate(fcrit.split()):
            if i % 2 == 0:
                attrs.append(item)
            if i % 2 == 1:
                ranges.append(item)
        return attrs, ranges

    def is_non_structural_attr(criteria):
        crit_attrs = set(re.findall(r'(\w+)/\s+-?[0-9]+[<>][0-9]+\s*', criteria))
        if len(crit_attrs) == 0:
            crit_attrs = set(re.findall(r'(\w+\.\w+)\s+[0-9]+', criteria))
        attr_list = set(amodel.corp.get_posattrs())
        return crit_attrs <= attr_list

    result = {}
    fcrit_is_all_nonstruct = True
    for fcrit_item in fcrit:
        fcrit_is_all_nonstruct = (fcrit_is_all_nonstruct and is_non_structural_attr(fcrit_item))
    if fcrit_is_all_nonstruct:
        rel_mode = 1
    else:
        rel_mode = 0
    corp_info = await amodel.get_corpus_info(amodel.args.corpname)

    args = FreqCalcArgs(
        corpname=amodel.corp.corpname,
        subcname=amodel.corp.subcorpus_id,
        subcpath=amodel.subcpath,
        user_id=req.session_get('user', 'id'),
        q=amodel.args.q,
        cutoff=0,
        flimit=flimit,
        fcrit=fcrit,
        fpage=amodel.args.fpage,
        fpagesize=amodel.args.fpagesize,
        freq_sort=freq_sort if freq_sort else 'freq',  # making sure it is always set for consistent caching
        rel_mode=rel_mode,
        collator_locale=corp_info.collator_locale)
    amodel.search_backend.require('freqs')
    calc_result = await amodel.search_backend.freqs.calculate(args)
    result.update(
        fcrit=[dict(n=f, label=f.split(' ', 1)[0]) for f in fcrit],
        fcrit_async=[dict(n=f, label=f.split(' ', 1)[0]) for f in fcrit_async],
        Blocks=calc_result['data'],
        paging=0,
        concsize=calc_result['conc_size'],
        fpagesize=amodel.args.fpagesize)

    if not result['Blocks'][0]:
        logging.getLogger(__name__).warning('freqs - empty list: %s' % (result,))
        result.update(
            message=('error', req.translate('Empty list')),
            Blocks=[],
            paging=0,
            FCrit=[],
            fcrit=[],
            fcrit_async=[]
        )
    else:
        if len(result['Blocks']) == 1:  # paging
            result['paging'] = 1
            result['lastpage'] = calc_result['lastpage']

        for b in result['Blocks']:
            for item in b['Items']:
                item['pfilter'] = {}
                item['nfilter'] = {}
                # generating positive and negative filter references
        for b_index, block in enumerate(result['Blocks']):
            curr_fcrit = fcrit[b_index]
            attrs, ranges = parse_fcrit(curr_fcrit)
            for level, (attr, range) in enumerate(zip(attrs, ranges)):
                attr = attr.split('/')[0]
                for ii, item in enumerate(block['Items']):
                    if not item['freq']:
                        continue
                    if '.' not in attr:
                        if attr in amodel.corp.get_posattrs():
                            fquery = []
                            # for each freq. level item, we generate
                            # the same conjunction of all freq levels as p/n filter
                            for level2, (attr2, range2) in enumerate(zip(attrs, ranges)):
                                try:
                                    begin, end = range2.split('~')
                                except ValueError:
                                    begin = end = range2
                                attr2 = attr2.split('/')
                                icase = '(?i)' if len(attr2) > 1 and "i" in attr2[1] else ''
                                attr2 = attr2[0]
                                wwords = item['Word'][level2]['n'].split('  ')  # two spaces
                                fquery_item = f'{begin} {end} 0 '
                                fquery_item += ''.join(
                                    [f'[{attr2}="{icase}{escape_attr_val(w)}"]' for w in wwords])
                                fquery.append(fquery_item)
                        else:  # structure number
                            fquery = [
                                '0 0 1 [] within <{} #{}/>'.format(attr, item['Word'][0]['n'].split('#')[1])]
                    else:  # text types
                        structname, attrname = attr.split('.')
                        if amodel.corp.get_conf(structname + '.NESTED'):
                            block['unprecise'] = True
                        fquery = ['0 0 1 ' + struct_attr_filter_query(
                            structname, attrname, item['Word'][0]['n'], amodel.search_backend.query_language)]
                    if not item['freq']:
                        continue
                    item['pfilter']['q2'] = [f'p{fq}' for fq in fquery]
                    if len(attrs) == 1 and item['freq'] <= calc_result['conc_size']:
                        item['nfilter']['q2'] = [f'n{fq}' for fq in fquery]
                        # adding no error, no correction (originally for CUP)
        errs, corrs, err_block, corr_block = 0, 0, -1, -1
        for b_index, block in enumerate(result['Blocks']):
            curr_fcrit = fcrit[b_index]
            if curr_fcrit.split()[0] == 'err.type':
                err_block = b_index
                for item in block['Items']:
                    errs += item['freq']
            elif curr_fcrit.split()[0] == 'corr.type':
                corr_block = b_index
                for item in block['Items']:
                    corrs += item['freq']
        freq = calc_result['conc_size'] - errs - corrs
        if freq > 0 and err_block > -1 and corr_block > -1:
            pfilter = {'q': 'p0 0 1 ([] within ! <err/>) within ! <corr/>'}
            cc = await amodel.search_backend.conc.get_conc(
                corp=amodel.corp, user_id=req.session_get('user', 'id'),
                q=amodel.args.q + [pfilter[0][1]], fromp=amodel.args.fromp,
                pagesize=amodel.args.pagesize, asnc=False)
            freq = cc.size()
            err_nfilter, corr_nfilter = {}, {}
            if freq != calc_result['conc_size']:
                # TODO err/corr stuff is untested
                err_nfilter = {'q': 'p0 0 1 ([] within <err/>) within ! <corr/>'}
                corr_nfilter = {'q': 'p0 0 1 ([] within ! <err/>) within <corr/>'}
            result['NoRelSorting'] = True
            result['Blocks'][err_block]['Items'].append(
                {'Word': [{'n': 'no error'}], 'freq': freq,
                 'pfilter': pfilter, 'nfilter': err_nfilter})
            result['Blocks'][corr_block]['Items'].append(
                {'Word': [{'n': 'no correction'}], 'freq': freq,
                 'pfilter': pfilter, 'nfilter': corr_nfilter})

        amodel.add_save_menu_item(
            'CSV', save_format='csv',
            hint=req.translate('Saves at most {0} items. Use "Custom" for more options.').format(
                amodel.CONC_QUICK_SAVE_MAX_LINES))
        amodel.add_save_menu_item(
            'XLSX', save_format='xlsx',
            hint=req.translate('Saves at most {0} items. Use "Custom" for more options.').format(
                amodel.CONC_QUICK_SAVE_MAX_LINES))
        amodel.add_save_menu_item(
            'XML', save_format='xml',
            hint=req.translate('Saves at most {0} items. Use "Custom" for more options.').format(
                amodel.CONC_QUICK_SAVE_MAX_LINES))
        amodel.add_save_menu_item(
            'TXT', save_format='txt',
            hint=req.translate('Saves at most {0} items. Use "Custom" for more options.').format(
                amodel.CONC_QUICK_SAVE_MAX_LINES))
        amodel.add_save_menu_item(req.translate('Custom'))

    result['coll_form_args'] = CollFormArgs().update(amodel.args).to_dict()
    result['freq_form_args'] = FreqFormArgs().update(amodel.args).to_dict()
    result['ctfreq_form_args'] = CTFreqFormArgs().update(amodel.args).to_dict()
    result['text_types_data'] = await amodel.tt.export_with_norms(ret_nums=True)
    result['quick_save_row_limit'] = amodel.FREQ_QUICK_SAVE_MAX_LINES
    await amodel.export_query_forms(result)
    return result


async def _freqml(amodel: ConcActionModel, req: KRequest[MLFreqRequestArgs], resp: KResponse):
    """
    multilevel frequency list
    """
    args = req.mapped_args
    fcrit = multi_level_crit(args.freqlevel, args)
    result = await _freqs(
        amodel,
        req,
        fcrit=(fcrit,), fcrit_async=(), flimit=args.flimit, freq_sort='')
    result['ml'] = 1
    req.session['last_freq_level'] = args.freqlevel
    tmp = defaultdict(lambda: [])
    for i in range(1, args.freqlevel + 1):
        tmp['mlxattr'].append(getattr(args, 'ml{0}attr'.format(i), 'word'))
        tmp['mlxctx'].append(getattr(args, 'ml{0}ctx'.format(i), '0'))
        tmp['mlxpos'].append(getattr(args, 'ml{0}pos'.format(i), 1))
        tmp['mlxicase'].append(getattr(args, 'ml{0}icase'.format(i), ''))
    tmp = dict(tmp)
    tmp['flimit'] = args.flimit
    tmp['freq_sort'] = args.freq_sort

    result['freq_form_args'] = tmp
    result['freq_type'] = 'tokens'
    result['alpha_level'] = '0.05'
    return result


@bp.route('/freqml')
@http_action(
    template='freqs.html', page_model='freq', action_model=ConcActionModel,
    mapped_args=MLFreqRequestArgs)
async def freqml(amodel: ConcActionModel, req: KRequest[MLFreqRequestArgs], resp: KResponse):
    try:
        await amodel.search_backend.conc.require_existing_conc(amodel.corp, amodel.args.q, amodel.args.cutoff)
        return await _freqml(amodel, req, resp)
    except ConcNotFoundException:
        amodel.go_to_restore_conc('freqml')


@dataclass
class FreqttActionArgs:
    flimit: IntOpt = 0
    alpha_level: StrOpt = '0.05'
    freq_sort: StrOpt = ''
    fttattr: ListStrOpt = field(default_factory=list)
    fttattr_async: ListStrOpt = field(default_factory=list)


@bp.route('/freqtt')
@http_action(
    access_level=2, template='freqs.html', action_model=ConcActionModel, page_model='freq',
    mapped_args=FreqttActionArgs)
async def freqtt(amodel: ConcActionModel, req: KRequest[FreqttActionArgs], resp: KResponse):
    if not req.mapped_args.fttattr:
        raise ConcordanceQueryParamsError(req.translate('No text type selected'))
    ans = await _freqs(
        amodel, req,
        fcrit=tuple(f'{a} 0' for a in req.mapped_args.fttattr),
        fcrit_async=tuple(f'{a} 0' for a in req.mapped_args.fttattr_async),
        flimit=req.mapped_args.flimit,
        freq_sort=req.mapped_args.freq_sort)
    ans['freq_type'] = 'text-types'
    ans['alpha_level'] = req.mapped_args.alpha_level
    return ans


async def _freqct(amodel: ConcActionModel, req: KRequest, resp: KResponse, max_result_size: int):
    args = Freq2DCalcArgs(
        corpname=amodel.corp.corpname,
        subcorpus_id=amodel.corp.subcorpus_id,
        subcorpora_dir=amodel.subcpath,
        user_id=req.session_get('user', 'id'),
        q=amodel.args.q,
        cutoff=amodel.args.cutoff,
        ctminfreq=int(req.args.get('ctminfreq', '1')),
        ctminfreq_type=req.args.get('ctminfreq_type'),
        fcrit=f'{amodel.args.ctfcrit1} {amodel.args.ctfcrit2}',
        max_result_size=max_result_size)
    try:
        amodel.search_backend.require('freqs')
        freq_data = await amodel.search_backend.freqs.calculate_2d(args)
    except UserReadableException as ex:
        freq_data = dict(data=[], full_size=0)
        resp.add_system_message('error', str(ex))
    amodel.add_save_menu_item('XLSX', save_format='xlsx')

    ans = dict(
        freq_type='2-attribute',
        attr1=amodel.args.ctfcrit1.split(' ', 1)[0],
        attr2=amodel.args.ctfcrit2.split(' ', 1)[0],
        data=freq_data,
        freq_form_args=FreqFormArgs().update(amodel.args).to_dict(),
        coll_form_args=CollFormArgs().update(amodel.args).to_dict(),
        ctfreq_form_args=CTFreqFormArgs().update(amodel.args).to_dict()
    )
    ans['text_types_data'] = await amodel.tt.export_with_norms(ret_nums=True)
    ans['quick_save_row_limit'] = 0
    await amodel.export_query_forms(ans)
    return ans


@bp.route('/freqct')
@http_action(action_model=ConcActionModel, access_level=2, page_model='freq', template='freqs.html')
async def freqct(amodel: ConcActionModel, req: KRequest, resp: KResponse):
    """
    """
    no_anonym_acc = settings.get_bool('global', 'no_anonymous_access', False)
    max_result_size = CT_MAX_RESULT_SIZE_UNLIMITED if no_anonym_acc else CT_MAX_RESULT_SIZE_LIMITED
    try:
        await amodel.search_backend.conc.require_existing_conc(amodel.corp, amodel.args.q, amodel.args.cutoff)
        return await _freqct(amodel, req, resp, max_result_size)
    except ConcNotFoundException:
        amodel.go_to_restore_conc('freqct')


@bp.route('/export_freqct', methods=['POST'])
@http_action(action_model=UserActionModel, access_level=2, return_type='plain')
async def export_freqct(amodel: UserActionModel, req: KRequest, resp: KResponse):
    with plugins.runtime.EXPORT_FREQ2D as plg:
        data = req.json
        exporter = plg.load_plugin(req.args.get('saveformat'))
        if req.args.get('savemode') == 'table':
            exporter.set_content(attr1=data['attr1'], attr2=data['attr2'],
                                 labels1=data.get('labels1', []), labels2=data.get('labels2', []),
                                 alpha_level=data['alphaLevel'], min_freq=data['minFreq'],
                                 min_freq_type=data['minFreqType'], data=data['data'])
        elif req.args.get('savemode') == 'flat':
            exporter.set_content_flat(headings=data.get('headings', []), alpha_level=data['alphaLevel'],
                                      min_freq=data['minFreq'], min_freq_type=data['minFreqType'],
                                      data=data['data'])
        resp.set_header('Content-Type', exporter.content_type())
        resp.set_header(
            'Content-Disposition',
            f'attachment; filename="{amodel.args.corpname}-2dfreq-distrib.xlsx"')
    return exporter.raw_content()


@dataclass
class SavefreqArgs:
    fcrit: List[str]
    freq_sort: List[str]
    flimit: IntOpt = 0
    saveformat: StrOpt = 'txt'
    from_line: IntOpt = 1
    to_line: IntOpt = field(default_factory=lambda: sys.maxsize)
    colheaders: IntOpt = 0
    heading: IntOpt = 0
    multi_sheet_file: IntOpt = 0


@bp.route('/savefreq')
@http_action(
    access_level=2, action_model=ConcActionModel, mapped_args=SavefreqArgs, return_type='plain')
async def savefreq(amodel: ConcActionModel, req: KRequest[SavefreqArgs], resp: KResponse):
    """
    save a frequency list
    """
    # Note that here we have a bit of collision between our web view pagination model and
    # model "from line ... to line" here in the "save frequency result". It means we have
    # to convert 0...to_line to a single page and then cut possible beginning up to "to_line"
    amodel.args.fpagesize = req.mapped_args.to_line
    amodel.args.fpage = 1
    # we need to get frequencies one by one, so they are sorted by the same column as on the web page
    data = await asyncio.gather(*(
        _freqs(amodel, req, fcrit=(fcrit,), flimit=req.mapped_args.flimit,
               freq_sort=freq_sort, fcrit_async=())
        for fcrit, freq_sort in zip(req.mapped_args.fcrit, req.mapped_args.freq_sort)
    ))

    result = None
    for item in data:
        if result is None:
            result = item
        else:
            result['fcrit'].extend(item['fcrit'])
            result['Blocks'].extend(item['Blocks'])
    for block in result['Blocks']:
        block['Items'] = block['Items'][req.mapped_args.from_line-1:] # here we must cut the unwanted beginning

    def mkfilename(suffix): return f'{amodel.args.corpname}-freq-distrib.{suffix}'
    with plugins.runtime.EXPORT as export:
        writer = export.load_plugin(req.mapped_args.saveformat, req.locale)

        resp.set_header('Content-Type', writer.content_type())
        resp.set_header(
            'Content-Disposition', f'attachment; filename="{mkfilename(req.mapped_args.saveformat)}"')
        await writer.write_freq(amodel, result, req.mapped_args)
        output = writer.raw_content()

    return output


@bp.route('/share_freq_table_via_mail', ['POST'])
@http_action(return_type='json', action_model=UserActionModel)
async def share_freq_table_via_mail(amodel: UserActionModel, req: KRequest, resp: KResponse):
    with plugins.runtime.AUTH as auth:
        user_info = await auth.get_user_info(amodel.plugin_ctx)
        user_email = user_info['email']
        username = user_info['username']
        smtp_server = mailing.smtp_factory()
        url = req.json.get('url')
        recip_email = req.json.get('email')
        if not recip_email:
            raise UserReadableException('Missing recipient e-mail')

        text = req.translate(
            'KonText user {} has sent to you a link to a frequency distribution table').format(username,) + ':'
        text += '\n\n'
        text += url + '\n\n'
        text += '\n---------------------\n'
        text += time.strftime('%d.%m. %Y %H:%M')
        text += '\n'

        msg = mailing.message_factory(
            recipients=[recip_email],
            subject=req.translate('KonText frequency table link'),
            text=text,
            reply_to=user_email)
        return dict(ok=mailing.send_mail(smtp_server, msg, [recip_email]))
