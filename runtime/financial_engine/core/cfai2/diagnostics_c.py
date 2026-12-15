"""Release C empirical reporting, paired benchmark and research-only sensitivity helpers."""
from decimal import Decimal as D
from statistics import stdev
from dataclasses import replace
from math import sqrt
from cfai.projection import _hash
from cfai.optimizer import hypervolume3
from .release_a import REGISTRY, BASE_ASSETS, EXTRA, Z, ONE, ForwardAsset, DistributionRates
from .risk_b1 import lower_tail, evaluate_bank
from .scenarios_b1 import build_bank
from .calibration_b1 import forward_anchor


def first_year_risk(bank,policy):
    """Same household bank first-year observations, not separately simulated matrix.
    Targets only, not realized holdings. Gross nominal before annual model fees.
    """
    ids=tuple(BASE_ASSETS)+tuple(policy.plan.extra_assets)
    rows=[{**{k:getattr(p.path.at(2026).returns,REGISTRY[k].factor) for k in BASE_ASSETS},**dict(p.years[0].extra_returns)} for p in bank.paths]
    def risk(values):
        values=list(values);n=len(values);loss=sorted(-v for v in values);ix=(95*n+99)//100-1
        return dict(mean=sum(values,Z)/n,volatility=stdev(values) if n>1 else None,negative_probability=D(sum(v<0 for v in values))/n,var95_loss=loss[ix],cvar95_loss=-lower_tail(values),sample_count=n)
    targets={'taxable':policy.target,**policy.registered}
    return dict(scope='first-year target risk; same joint bank; gross nominal before fees; estimates conditional on research calibration; no inference from small samples',asset_risk={k:dict(**risk(r[k] for r in rows),risk_factors=REGISTRY[k].risk_factors) for k in ids},portfolio_risk={a:risk(sum((r[k]*v for k,v in w.items()),Z) for r in rows) for a,w in targets.items()},non_market_risks={k:REGISTRY[k].risk_factors for k in ('INV02','INV12','INV13','INV14')})


def compare_search_runs(runs):
    """Equal attempted budgets; common observed objective scaling, explicit reference.
    Descriptive within-case search comparison, not a preregistered convergence proof.
    """
    if not runs:return {}
    if len({r['search_bank_digest'] for r in runs})!=1 or len({(r['settings']['search_paths'],len(r['search_attempts'])) for r in runs})!=1:raise ValueError('benchmark must share bank and attempt budget')
    pts=[];groups=[]
    for r in runs:
        g=[tuple(D(str(v)) for v in c['report']['objective_vector']) for c in r['search_candidates'] if c['report'].get('search_feasible',False)]
        groups.append(g);pts.extend(g)
    lo=[min(p[k] for p in pts) for k in range(3)] if pts else [Z]*3;hi=[max(p[k] for p in pts) for k in range(3)] if pts else [ONE]*3
    ref=(D('1.1'),)*3
    def normalize(p):return tuple((x-l)/(h-l) if h>l else Z for x,l,h in zip(p,lo,hi))
    return dict(scope='descriptive pooled feasible search objectives; common ex-post scaling and fixed normalized reference; actual path counts may differ',ideal=lo,nadir=hi,reference=ref,methods=[dict(method=r['settings']['method'],attempts=len(r['search_attempts']),unique=len(r['search_candidates']),feasible_candidates=len(g),search_path_evaluations=r['history'][-1]['path_evaluations'],normalized_hypervolume=hypervolume3([normalize(p) for p in g],ref)) for r,g in zip(runs,groups)])


def paired_delta(baseline,alternative):
    if baseline['bank_digest']!=alternative['bank_digest']:raise ValueError('paired comparisons require identical scenario bank')
    a,b=baseline['outcomes'],alternative['outcomes']
    if len(a)!=len(b) or [x['id'] for x in a]!=[x['id'] for x in b]:raise ValueError('path alignment mismatch')
    if any(x['status']!='valid' for x in [*a,*b]):return dict(status='unavailable_incomplete_coverage')
    d=[D(str(y['wealth']))-D(str(x['wealth'])) for x,y in zip(a,b)];n=len(d);mean=sum(d,Z)/n
    return dict(status='paired_descriptive',mean_wealth_delta=mean,paired_standard_error=stdev(d)/D(str(sqrt(n))) if n>1 else None,probability_wealth_improvement=D(sum(v>0 for v in d))/n,lower_tail_delta=lower_tail(d),scope='paired sample deltas; not multiple-comparison-adjusted inference')
