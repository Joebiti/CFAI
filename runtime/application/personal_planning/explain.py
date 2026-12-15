"""Small, bounded local Ollama selector over audited financial statements.
The model selects/order sentence IDs; it cannot introduce monetary values or advice.
"""
from collections import OrderedDict
from decimal import Decimal as D
import json, os, threading, time, urllib.request

MODEL=os.environ.get('CFAI_OLLAMA_MODEL','qwen2.5:1.5b')
ALLOWED={'qwen2.5:1.5b','qwen2.5:3b'}
CACHE=OrderedDict(); LOCK=threading.Lock(); GENERATION=threading.Lock()
class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self,*a,**k):raise ValueError('Redirect refused')
OPENER=urllib.request.build_opener(urllib.request.ProxyHandler({}),NoRedirect())

def cash(v):return f'${D(v):,.2f}'
def facts(p,age,topic,base=None,series=None):
    r=next((x for x in p['rows'] if x['age']==age),None)
    if r is None:raise ValueError('Year outside available projection')
    v=lambda k:D(r[k]); m=lambda k:cash(v(k))
    fs={}; graph=next((x for x in (series or []) if x['age']==age),None)
    if topic=='wealth':
        fs['a']=('At this age, closing comprehensive net worth on the graph is '+cash(graph['wealth'])+' in real CAD. ' if graph and graph.get('wealth') is not None else '')+'Terminal after-tax wealth in base-year dollars is '+cash(p['summary']['terminal_after_tax_real'])+'. Annual graph balances are before terminal liquidation.'
        fs['b']='The selected year closes with '+m('cash')+' cash, '+m('rrsp')+' RRSP, '+m('tfsa')+' TFSA and '+m('rrif')+' RRIF (nominal CAD).'
        fs['c']='The model records '+m('shortfall')+' of unmet spending in this year; positive net worth alone does not establish affordability.'
    elif topic=='tax':
        fs['a']='This year’s assessed income tax is '+m('tax')+' (nominal CAD), on taxable income of '+m('taxable_income')+'.'+(' Annual graph value: '+cash(graph['tax'])+' in real CAD.' if graph and graph.get('tax') is not None else '')+(' Cumulative real annual tax: '+cash(graph['cumtax'])+'.' if graph and graph.get('cumtax') is not None else '')
        fs['b']='Modeled deductions claimed: RRSP '+m('rrsp_deduction')+' and FHSA '+m('fhsa_deduction')+'. Deductions are not dollar-for-dollar tax savings.'
        if base:
            b=next(x for x in base['rows'] if x['age']==age);delta=v('tax')-D(b['tax']);fs['c']=('Annual tax equals baseline.' if delta==0 else 'Annual tax is '+cash(abs(delta))+(' higher' if delta>0 else ' lower')+' versus baseline.')+' This is a whole-strategy comparison.'
    elif topic=='contributions':
        fs['a']='Total new registered contributions: '+m('registered_contributions')+' annually ('+cash(v('registered_contributions')/12)+' monthly equivalent).'
        fs['b']='The modeled deposits are RRSP '+m('rrsp_contribution')+', TFSA '+m('tfsa_contribution')+' and FHSA '+m('fhsa_contribution')+'. These are new deposits, not account balances.'
        fs['c']='RRSP/FHSA deductions and TFSA tax-free treatment differ; actual deposits depend on modeled room and cash availability.'
    elif topic=='funding':
        for key,label in [('employment','Employment'),('business','Net business income'),('cpp','CPP'),('oas','OAS'),('gis','GIS'),('gains','Ontario GAINS'),('employer_pension','Employer pension'),('rrsp_withdrawal','RRSP withdrawals'),('rrif_withdrawal','RRIF withdrawals'),('tfsa_withdrawal','TFSA withdrawals'),('fhsa_withdrawal','FHSA withdrawals'),('taxable_sale','Non-registered sales'),('cwb','CWB cash credit')]:
            if key in ('cpp','oas','gis','gains','cwb') and p['benefits'][key]['status']!='assessed':continue
            if v(key)>0:fs[key]=label+' provides '+m(key)+' in modeled annual funds.'
        ordinary=v('external_income')-sum(v(k) for k in ('employment','business','cpp','oas','gis','gains','employer_pension'))
        distributions=v('investment_cash_flow')+v('taxable_purchase')-v('taxable_sale')
        if ordinary>0:fs['ordinary']='Cash interest / ordinary cash income residual: '+cash(ordinary)+'.'
        if distributions>0:fs['distributions']='Net investment distributions (excluding sales and purchases): '+cash(distributions)+'. Components are not individually recorded.'
        fs['coverage']='Modeled spending paid is '+m('spending')+' and unmet spending is '+m('shortfall')+'. Benefits are estimates, and withdrawals are not all taxable income.'
        # Deterministic default: three largest positive flows then coverage.
        fs=dict(sorted(((k,t) for k,t in fs.items() if k!='coverage'),key=lambda z: D(z[1].split('$')[1].split(' ')[0].rstrip('.').replace(',','')),reverse=True))|{'coverage':fs['coverage']}
    elif topic=='change':
        graph=next((x for x in (series or []) if x['age']==age),None)
        prior=next((x for x in (series or []) if x['age']==age-1),None)
        if graph and prior:
            dw=D(graph['wealth'])-D(prior['wealth']);fs['a']='Real closing wealth changed by '+cash(dw)+' from the preceding year. This is an observed change in the scenario, not a causal attribution.'
        else:fs['a']='This is the first available annual observation; no preceding annual closing wealth is recorded.'
        fs['b']='During this year the model records '+m('registered_contributions')+' in registered contributions, '+m('registered_taxable')+' in taxable registered withdrawals and '+m('registered_taxfree')+' in tax-free registered withdrawals.'
        fs['c']='Assessed tax is '+m('tax')+', spending paid is '+m('spending')+' and unmet spending is '+m('shortfall')+'. These flows do not individually explain the full wealth change; investment returns, liabilities and inflation also matter.'
    elif topic=='pension':
        for k,label in [('cpp','CPP'),('oas','OAS'),('gis','GIS'),('gains','Ontario GAINS')]:
            status=p['benefits'].get(k,{}).get('status');fs[k]=label+(': '+m(k)+' in modeled gross annual payments.' if status=='assessed' else ': Not assessed.')
        fs['coverage']='Benefit amounts are scenario estimates, not confirmed government entitlements. First payment years may be partial; application timing and actual amounts must be confirmed with Service Canada.'
    elif topic=='balances':
        fs['a']='Closing registered balances: RRSP '+m('rrsp')+', TFSA '+m('tfsa')+', FHSA '+m('fhsa')+' and RRIF '+m('rrif')+'.'
        fs['b']='Cash is '+m('cash')+' and non-registered investments are '+m('taxable')+'. These are balances, not annual deposits.'
        fs['c']='These financial accounts exclude property and liabilities; they need not equal comprehensive net worth.'
    else:raise ValueError('Unsupported explanation topic')
    return fs

def choose(fs, *, use_model=False):
    fallback=list(fs)[:3]
    if 'coverage' in fs and 'coverage' not in fallback:fallback[-1]='coverage'
    def result(ids,source,**extra):return dict(source=source,paragraphs=[fs[k] for k in ids],**extra)
    if not use_model:return result(fallback,'verified_facts')
    if MODEL not in ALLOWED:return result(fallback,'fallback',reason='Configured model is not an approved local model.')
    key=json.dumps([MODEL,'v1',fs],sort_keys=True)
    lookup_started=time.perf_counter_ns()
    with LOCK:
        if key in CACHE:
            CACHE.move_to_end(key)
            original=CACHE[key]
            # Keep original inference metadata separate from the current lookup.
            return dict(original,cached=True,paragraphs=list(original['paragraphs']),
                        original_inference_ms=original['elapsed_ms'],
                        original_load_ms=original['load_ms'],
                        original_generation_ms=original['generation_ms'],
                        elapsed_ms=round((time.perf_counter_ns()-lookup_started)/1e6,3),
                        load_ms=0,generation_ms=0)
    if not GENERATION.acquire(blocking=False):return result(fallback,'fallback',reason='Local model busy; try again after the active request.')
    started=time.monotonic()
    try:
        payload={'model':MODEL,'stream':False,'keep_alive':'15m','options':{'num_ctx':2048,'num_predict':64,'temperature':0},'format':{'type':'object','properties':{'ids':{'type':'array','items':{'type':'string','enum':list(fs)},'minItems':1,'maxItems':3}},'required':['ids'],'additionalProperties':False},'messages':[{'role':'system','content':'Select up to three statement IDs that best explain the chart for a beginner. Return only JSON with ids. Do not generate any financial facts.'},{'role':'user','content':json.dumps(fs)}]}
        req=urllib.request.Request('http://127.0.0.1:11434/api/chat',data=json.dumps(payload).encode(),headers={'Content-Type':'application/json'})
        with OPENER.open(req,timeout=18) as resp:raw=json.loads(resp.read(65536))
        ids=json.loads(raw['message']['content'])['ids']
        if not isinstance(ids,list) or not 1<=len(ids)<=3 or any(type(k) is not str or k not in fs for k in ids) or len(set(ids))!=len(ids):raise ValueError('Invalid selection')
        if 'coverage' in fs and 'coverage' not in ids:ids=(ids[:2]+['coverage'])
        out=result(ids,'ollama_ranked_verified_facts',model=MODEL,cached=False,elapsed_ms=round((time.monotonic()-started)*1000),load_ms=round(raw.get('load_duration',0)/1e6),generation_ms=round(raw.get('eval_duration',0)/1e6))
        with LOCK:
            CACHE[key]=out
            while len(CACHE)>256:CACHE.popitem(last=False)
        return out
    except Exception:
        return result(fallback,'fallback',reason='Ollama unavailable, timed out, or returned an invalid selection. Verified explanation shown instead.',elapsed_ms=round((time.monotonic()-started)*1000))
    finally:GENERATION.release()
