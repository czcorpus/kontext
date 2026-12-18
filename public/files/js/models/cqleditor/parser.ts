/*
 * Copyright (c) 2018 Charles University, Faculty of Arts,
 *                    Department of Linguistics
 * Copyright (c) 2018 Tomas Machalek <tomas.machalek@gmail.com>
 *
 * This program is free software; you can redistribute it and/or
 * modify it under the terms of the GNU General Public License
 * as published by the Free Software Foundation; version 2
 * dated June, 1991.
 *
 * This program is distributed in the hope that it will be useful,
 * but WITHOUT ANY WARRANTY; without even the implied warranty of
 * MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
 * GNU General Public License for more details.

 * You should have received a copy of the GNU General Public License
 * along with this program; if not, write to the Free Software
 * Foundation, Inc., 51 Franklin Street, Fifth Floor, Boston, MA  02110-1301, USA.
 */

import * as Kontext from '../../types/kontext.js';
import { AST, parse as parseQuery, SyntaxError } from 'cqlParser/parser';
import { IAttrHelper, NullAttrHelper } from './attrs.js';
import { List, pipe, tuple } from 'cnc-tskit';
import { ParsedAttr, ParsedPQItem, RuleCharMap } from './rules.js';

export type { ParsedAttr, ParsedPQItem } from './rules.js';

let currQueryLanguage:Kontext.QueryLanguage = 'manatee-cql';

/**
 * Set the query language of the current corpus (all the corpora involved
 * in a page are served by the same search backend). For 'pando-cql',
 * the parser accepts Pando CQL extensions.
 */
export function setQueryLanguage(lang:Kontext.QueryLanguage|undefined):void {
    currQueryLanguage = lang || 'manatee-cql';
}

export function isPandoQueryLanguage():boolean {
    return currQueryLanguage === 'pando-cql';
}

/**
 * Parser options (except for startRule and tracer) for the current query language
 */
export function getParserOptions():{pando:boolean} {
    return {pando: isPandoQueryLanguage()};
}

/**
 * Create a "within" clause restricting a query to structures with an attribute
 * matching a value (the value is used as it is, i.e. as a regular expression)
 * in the current query language.
 */
export function structAttrWithin(struct:string, attr:string, value:string):string {
    return isPandoQueryLanguage() ?
        `within ${struct}_${attr}="${value}"` :
        `within <${struct} ${attr}="${value}" />`;
}

export function emptyAST():AST {
    return {withinOrContainingList: [], sequence: []};
}

export function isTokenlessQuery(ast:AST):boolean {
    return pipe(
        Array.isArray(ast.sequence) ? ast.sequence : [],
        List.flatMap(
            x => x
        ),
        List.foldl(
            ([numTokens, numTags], x) => tuple(
                numTokens + (x.repetitionType === 'atom-query' ? 1 : 0),
                numTags + (x.repetitionType !== 'atom-query' ? 1 : 0)
            ),
            tuple(0, 0)
        ),
        ([numTokens, numTags]) => {
            if (numTokens === 0 && numTags > 0) {
                return true
            }
            return false
        }
    )
}

/**
 * ParserStack is used along with PEG parser to walk
 * through rules (enter, exit, fail) and insert rule
 * marks to the query via RuleCharMap instance.
 */
class ParserStack {

    private stack:Array<{rule:string; lastPos:number}>;

    private rcMap:RuleCharMap;

    private lastPos:number;


    constructor(rcMap:RuleCharMap) {
        this.stack = [];
        this.rcMap = rcMap;
        this.lastPos = 0;
    }

    push(rule:string, lastPos:number):void {
        this.stack.push({
            rule: rule,
            lastPos: lastPos
        });
    }

    pop(lastPos:number):void {
        const v = this.stack.pop();
        if (this.isTerminal(v.rule)) {
            if (v.lastPos < lastPos) {
                this.rcMap.set(v.lastPos, lastPos, v.rule);
                this.lastPos = Math.max(this.lastPos, lastPos);
            }

        } else {
            this.rcMap.addNonTerminal(v.lastPos, lastPos, v.rule);
        }
    }

    popFail(rule:string, lastPos:number):void {
        this.stack.pop();
    }

    private isTerminal(rule:string):boolean {
        return !!/^[A-Z_]+$/.exec(rule);
    }

    getLastPos():number {
        return this.lastPos;
    }
}


const escapeQuery = (v:string):string => {
    return v.replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;');
};


interface HSArgs {
    query:string;
    applyRules:Array<string>;
    he:Kontext.Translator;
    ignoreErrors:boolean;
    attrHelper:IAttrHelper;
    parserRecoverIdx:number;
    wrapLongQuery:boolean;
    wrapRange:(startIdx:number, endIdx:number)=>[string, string];
}



export interface ParsedQuery {
    ast:AST;
    highlighted:string;
    parsedAttrs:Array<ParsedAttr>;
    parsedPqItems:Array<ParsedPQItem>;
    errMsg:string;
}

function _highlightSyntax({
    query,
    applyRules,
    he,
    ignoreErrors,
    attrHelper,
    parserRecoverIdx,
    wrapLongQuery,
    wrapRange
}:HSArgs):ParsedQuery {

    const rcMap = new RuleCharMap(query, he, attrHelper, wrapLongQuery, wrapRange);
    const stack = new ParserStack(rcMap);
    const wrapUnrecognizedPart = (v:string, numParserRecover:number, error:SyntaxError):[string, string|undefined] => {
        if (numParserRecover === 0 && error) {
            const title = he.translate(
                'query__unrecognized_input_{wrongChar}{position}',
                {
                    wrongChar: error.found,
                    position: error.location?.start.column
                }
            );
            const style = 'text-decoration: underline dotted red';
            return tuple(
                `<span title="${escapeQuery(title)}" style="${style}">` + escapeQuery(v) + '</span>',
                title
            );

        }
        return tuple(escapeQuery(v), undefined);
    }

    let parseError:SyntaxError = null;
    let ast:AST = emptyAST();
    try {
        ast = parseQuery(query, {
            ...getParserOptions(),
            startRule: applyRules[0],
            tracer: {
                trace: (v) => {
                    switch (v.type) {
                        case 'rule.enter':
                            stack.push(v.rule, v.location.start.offset);
                        break;
                        case 'rule.fail':
                            stack.popFail(v.rule, v.location.end.offset);
                        break;
                        case 'rule.match':
                            stack.pop(v.location.end.offset);
                        break;
                    }
                }
            }
        });

    } catch (e) {
        if (!(e instanceof SyntaxError)) {
            console.error("ERROR: ", e);
        }
        parseError = e;
        if (!ignoreErrors) {
            throw e;
        }
    }
    const lastPos = stack.getLastPos();
    const [ans, parsedAttrs, parsedPqItems] = rcMap.generate();

    if (query.length === 0) {
        return {
            ast: emptyAST(),
            highlighted: '',
            parsedAttrs: [],
            parsedPqItems: [],
            errMsg: undefined
        };

    } else if (lastPos < query.length && applyRules.length > 1) {
        // try to apply a partial rule to the rest of the query
        const srch = /^([^\s]+|)(\s+)(.+)$/.exec(query.substr(lastPos));
        if (srch !== null) {
            const parsed = _highlightSyntax({
                query: srch[3],
                applyRules: srch[1].trim() !== '' ? applyRules.slice(1) : applyRules,
                he: he,
                ignoreErrors: true,
                attrHelper,
                wrapLongQuery: false,
                wrapRange,
                parserRecoverIdx: parserRecoverIdx + 1
            });

            const [subQueryHighlight, err] = wrapUnrecognizedPart(srch[1] + srch[2], parserRecoverIdx, parseError);
            return {
                ast,
                highlighted: ans + subQueryHighlight + parsed.highlighted,
                parsedAttrs,
                parsedPqItems,
                errMsg: err
            };
        }
    }
    const [subQueryHighlight, err] = wrapUnrecognizedPart(query.substr(lastPos), parserRecoverIdx, parseError);
    return {
        ast,
        highlighted: ans + (query.substr(lastPos).length > 0 ? subQueryHighlight : ''),
        parsedAttrs,
        parsedPqItems,
        errMsg: query.length > lastPos ? err : undefined
    };
}

export function getApplyRules(querySuperType:Kontext.QuerySupertype):Array<string> {
    switch (querySuperType) {
        case 'pquery':
            return ['PQuery', 'Query', 'WithinContainingPart', 'Sequence', 'RegExpRaw'];
        case 'conc':
            return ['Query', 'WithinContainingPart', 'Sequence', 'RegExpRaw'];
        case 'wlist':
            return ['RegExpRaw'];
        case 'kwords':
            return ['RegExpRaw'];
    }
}

/**
 * highlightSyntax generates a syntax highlighting
 * for a query by embedding an HTML markup into
 * the resulting string. It also provides a list
 * of detected attributes and structures and paradigmatic
 * query sub-queries.
 *
 * @return a 4-tuple (
 *   highlighted query,
 *   list of detected attributes,
 *   list of detected paradigm. query sub-queries
 *   syntax error
 * )
 */
export function highlightSyntax(
    {
        query, querySuperType, he, attrHelper, wrapRange
    }:{
        query:string,
        querySuperType:Kontext.QuerySupertype,
        he:Kontext.ComponentHelpers,
        attrHelper:IAttrHelper,
        wrapRange:((startIdx:number, endIdx:number)=>[string, string])|undefined,
    }):ParsedQuery {

    return _highlightSyntax({
        query,
        applyRules: getApplyRules(querySuperType),
        he,
        ignoreErrors: true,
        attrHelper: attrHelper ? attrHelper : new NullAttrHelper(),
        wrapLongQuery: false,
        wrapRange,
        parserRecoverIdx: 0
    });
}

/**
 *
 * @return a 4-tuple (
 *      highlighted query,
 *      list of detected attributes,
 *      list of detected Paradigm. query blocks,
 *      syntax error
 * )
 */
export function highlightSyntaxStatic(
    {
        query,
        querySuperType,
        he,
        wrapLongQuery
    }:{
        query:string,
        querySuperType:Kontext.QuerySupertype,
        he:Kontext.Translator,
        wrapLongQuery?:boolean
    }):ParsedQuery {

    return _highlightSyntax({
        query,
        applyRules: getApplyRules(querySuperType),
        he,
        ignoreErrors: true,
        attrHelper: new NullAttrHelper(),
        wrapLongQuery: wrapLongQuery === undefined ? true : wrapLongQuery,
        wrapRange: undefined,
        parserRecoverIdx: 0
    });
}