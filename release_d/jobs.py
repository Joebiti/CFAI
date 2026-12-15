"""Isolated local jobs: immutable input, atomic results, exact resume contracts."""
from dataclasses import asdict,replace
from decimal import Decimal as D
from pathlib import Path
import json, os, sys, time, traceback, hashlib
from scipy.stats import beta
from app_support import ROOT,Settings,source_fingerprint,environment,restore_policy,rows_from,_hash
from cfai2.search_c3 import search_c3
from cfai2.paths_c3 import evaluate_bank_c3,aggregate_c
from cfai2.scenarios_c3 import bank_for
from cfai2.scenarios_b1 import apply_scenario
from cfai2.release_c3 import evaluate
from cfai2.performance_c2 import accelerated
from cfai2.preferences import capacity,REGISTRY
from cfai2.diagnostics_c import first_year_risk,paired_delta
from cfai2.research_c1 import risk_dimensions,independent_comparison
from .intake import resolve,decode,json_safe,preview
from .action_plans import enrich
from cfai2.release_a import EXTRA
from cfai2.calibration_b1 import forward_anchor
from app_support import extra_assumptions
from .storage import pack,unpack,remove

MODES={'preview':dict(population_size=4,generations=1,search_paths=2,refine_paths=8,holdout_paths=32,finalists=2),'explore':dict(population_size=8,generations=3,search_paths=8,refine_paths=32,holdout_paths=128,finalists=3)}
# Larger optional model-conditional interactive validation. The academic protocol stays separate.
MODES['extended']=dict(population_size=8,generations=3,search_paths=8,refine_paths=128,holdout_paths=1024,finalists=3)
MODES.update(expanded_preview=MODES['preview'].copy(),expanded_explore=MODES['explore'].copy(),expanded_extended=MODES['extended'].copy())
SCOPE=json.loads((ROOT/'release_c3_evidence/protocol.json').read_text())['financial_scope']
METHODS={'hybrid':('hybrid','full'),'grouped':('native','active_grouped'),'random':('random','full')}

def app_fingerprint():
    return _hash({p.name:hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted(Path(__file__).parent.glob('*.py'))})
def build_contract(selection,mode,method):
    if mode not in MODES or method not in METHODS:raise ValueError('Unknown interactive budget or method.')
    packet=resolve(selection);decode(packet,check_baseline=True)
    m,variant=METHODS[method];settings=Settings(**MODES[mode],method=m,seed=220401,bank_seed=220402)
    return json_safe(dict(version='cfai2_d_job_v1',source=source_fingerprint(),app_source=app_fingerprint(),environment=environment(),selection=selection,profile_digest=_hash(packet),mode=mode,method=method,settings=asdict(settings),variant=variant,cost_bps=10,holdout_seed=220404 if mode.endswith('extended') else 220403,bank_model='monthly_proxy_sensitivity' if mode.startswith('expanded_') else 'baseline',universe='expanded_research_only' if mode.startswith('expanded_') else 'core',batch_size=32 if mode.endswith('extended') else 8))

def run_job(folder):
    folder=Path(folder);c=unpack(folder/'input.json');packet=resolve(c['selection']);q,o,w,rg,b,p,s=decode(packet)
    if c!=build_contract(c['selection'],c['mode'],c['method']):raise ValueError('Job input or source changed; start a new job.')
    profile=preview(packet);extras=None
    if c['universe']=='expanded_research_only':
        q=q.model_copy(update={'preferences':q.preferences.model_copy(update={'permitted_opportunities':tuple(dict.fromkeys((*q.preferences.permitted_opportunities,*EXTRA)))})})
        anchors=forward_anchor(q);s=s.model_copy(update={'extra_forward_overrides':anchors});extras=extra_assumptions(q,anchors)
    cid=_hash(c);settings=Settings(**c['settings']);t=time.perf_counter()
    def event(stage,**details):pack(folder/'progress.json',json_safe(dict(stage=stage,elapsed_seconds=time.perf_counter()-t,**details)))
    sf=folder/'search.json';cp=folder/'generation.json'
    if sf.exists():
        saved=unpack(sf)
        if saved['contract_digest']!=cid:raise ValueError('Search identity mismatch.')
        result=saved['result']
    else:
        state=None
        if cp.exists():
            saved=unpack(cp)
            if saved['contract_digest']!=cid:raise ValueError('Checkpoint identity mismatch.')
            state=saved['state']
        event('search',message='Searching candidate strategies',total_generations=settings.generations)
        def on_progress(x):event(x.get('stage','search'),**{k:v for k,v in x.items() if k!='stage'},total_generations=settings.generations)
        result=search_c3(q,o,w,rg,b,p,s,settings,variant=c['variant'],extras=extras,cost_bps=c['cost_bps'],bank_model=c['bank_model'],checkpoint=lambda x:pack(cp,dict(contract_digest=cid,state=x)),resume_state=state,progress=on_progress)
        result=json_safe(result);pack(sf,dict(contract_digest=cid,result=result));remove(cp)
    selected=result['selected'];keys=[x['key'] for x in selected]
    if keys!=result['selected_before_holdout'] or _hash(keys)!=result['selection_digest'] or len(keys)!=len(set(keys)) or not 1<=len(keys)<=4:raise ValueError('Invalid frozen shortlist.')
    bank=bank_for(q,s,seed=c['holdout_seed'],paths=settings.holdout_paths,label='release_d_interactive_independent_v1',model=c['bank_model']);bd=bank.digest
    if bd==result['search_bank_digest']:raise ValueError('Independent bank required.')
    total=settings.holdout_paths*len(keys);done=0;new=0;compute=0.;final=[]
    for i,item in enumerate(selected):
        policy=restore_policy(item);rows=[]
        for a in range(0,settings.holdout_paths,c['batch_size']):
            end=min(a+c['batch_size'],settings.holdout_paths);sub=replace(bank,paths=bank.paths[a:end]);identity=dict(contract=cid,key=policy.key,bank=sub.digest,start=a,end=end);dest=folder/f'batch_{i:02d}_{a:06d}.json'
            if dest.exists():
                v=unpack(dest)
                if v['identity']!=identity:raise ValueError('Batch identity mismatch.')
                outcomes=v['outcomes'];reused=True
            else:
                start=time.perf_counter();report=evaluate_bank_c3(q,o,policy.target,policy.registered,policy.plan,sub,cost_bps=c['cost_bps']);outcomes=json_safe(report['outcomes']);pack(dest,dict(identity=identity,outcomes=outcomes));new+=end-a;compute+=time.perf_counter()-start;reused=False
            batch=rows_from(outcomes)
            if [x.id for x in batch]!=list(range(a,end)):raise ValueError('Incomplete batch.')
            rows.extend(batch);done+=len(batch);event('holdout',completed=done,total=total,reused=reused,eta_seconds=compute/new*(total-done) if new else None)
        report=aggregate_c(rows,expected_ids=tuple(range(settings.holdout_paths)),target=q.retirement.wealth_target_real,minimum_success=capacity(q)['minimum_path_success'],bank_digest=bd,bank_label=bank.label)
        success=report['confirmed_successes'];lower=float(beta.ppf(.05/len(keys),success,settings.holdout_paths-success+1)) if success else 0.
        met=bool(item['refined'].get('search_feasible',False) and not report['unsupported_paths'] and report.get('confidence_threshold_met',False) and D(str(lower))>=report['minimum_success'])
        risk=first_year_risk(bank,policy)
        # A single common independent path, explicitly not the expected trajectory.
        example=None;reason=None;terminal_tax=None;opening_actual=None
        if rows[0].status=='valid':
            path=bank.paths[0];sq,sp,income,extra=apply_scenario(q,policy.plan,path);home=q.retirement.source.client_profile.residence
            primary={y.year:max(D(0),min(D('.25'),home.mortgage.renewal_rate+y.mortgage_market_quote-path.years[0].mortgage_market_quote)) for y in path.years} if home and home.mortgage else None
            with accelerated():detail=evaluate(sq,o,policy.target,policy.registered,sp,income_factors=income,extra_returns=extra,primary_renewal_rates=primary,include_risk=False,cost_bps=c['cost_bps'])
            if detail['after_tax_wealth_real']!=rows[0].wealth or detail['income_tax_pv']!=rows[0].taxes:raise ArithmeticError('Detailed trajectory does not match independent path.')
            example=detail['annual'];terminal_tax=detail['terminal_incremental_income_tax'];opening_actual=detail['opening_allocation']
        else:reason=rows[0].reason
        final.append(dict(key=policy.key,role='baseline' if i==0 else 'alternative' if item['refined'].get('search_feasible') else 'least_violation_diagnostic',policy=policy.payload,refined=item['refined'],holdout=report,simultaneous_exact_lower_95=lower,holdout_threshold_met=met,risk_dimensions=risk_dimensions(report,risk),market_risk=risk,example_path=example,example_path_unavailable=reason,example_terminal_tax=terminal_tax,example_opening_allocation=opening_actual))
    for x in final:
        x['paired_baseline_comparison']=paired_delta(final[0]['holdout'],x['holdout']);x['independent_comparison']=independent_comparison(final[0]['holdout'],x['holdout'])
    enrich(final,profile)
    output=json_safe(dict(schema='cfai2_d_report_v1',scope='Expanded research-only ETF universe and monthly calibration sensitivity; provisional assumptions, not core advice.' if extras else 'Interactive fictional research only; not final academic validation or personal financial advice.',contract=c,case=packet['case'],profile_digest=c['profile_digest'],selection_digest=result['selection_digest'],search_history=result['history'],search_path_evaluations=result['search_path_evaluations'],independent_path_evaluations=total,bank_manifest=bank.manifest,limitations=SCOPE,final=final,status='interactive_threshold_met_for_alternative' if any(x['holdout_threshold_met'] for x in final[1:]) else 'no_alternative_validated_at_required_threshold'))
    pack(folder/'report.json',output);event('complete',completed=total,total=total)
    return output

def worker_main(folder):
    try:run_job(folder)
    except Exception as e:
        traceback.print_exc();pack(Path(folder)/'error.json',dict(message=str(e)[:2000],kind=type(e).__name__));return 1
    return 0
if __name__=='__main__':raise SystemExit(worker_main(sys.argv[1]))
