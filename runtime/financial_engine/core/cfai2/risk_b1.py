"""D37-D43/D51-D52: complete path accounting and fixed objectives.
No unsupported path may produce an objective vector. Programming errors propagate.
"""
from dataclasses import dataclass,asdict
from decimal import Decimal as D
from math import sqrt
from statistics import NormalDist
from cfai.projection import ProjectionRejected,_hash
from cfai2.release_a import Z,ONE,REGISTRY
from cfai2.preferences import capacity
from .release_b1 import evaluate
from .scenarios_b1 import apply_scenario

@dataclass(frozen=True)
class PathOutcome:
    id:int
    status:str
    wealth:D|None=None
    taxes:D|None=None
    financial_success:bool=False
    policy_success:bool=False
    property_acquired:bool=False
    property_year:int|None=None
    credit_draw:D=Z
    reason:str|None=None
    max_financial_equity_weight:D=Z
    max_single_equity_weight:D=Z
    unmet_expenses:D=Z
    debt_shortfall:D=Z
    reserve_shortfall:D=Z
    max_property_share:D=Z
    max_combined_ltv:D=Z
    rrif_shortfall:D=Z
    elapsed_years:int=0


def lower_tail(values,alpha=D('.05')):
    if not values or not Z<alpha<=ONE:raise ValueError('nonempty finite lower tail required')
    v=sorted(values);mass=alpha*D(len(v));n=int(mass);fraction=mass-n
    return (sum(v[:n],Z)+(v[n]*fraction if n<len(v) else Z))/mass


def wilson_lower(success,n,confidence=.95):
    if not 0<=success<=n or n<=0 or not .5<confidence<1:raise ValueError('invalid binomial inputs')
    p=success/n;z=NormalDist().inv_cdf(confidence);return max(0.,(p+z*z/(2*n)-z*sqrt(p*(1-p)/n+z*z/(4*n*n)))/(1+z*z/n))


def measure(q,report,id):
    cap=capacity(q);maxeq=maxsingle=Z
    for y in report['annual']:
        assets={k:v['value'] for k,v in y['taxable'].items()};assets['INV02']=y['gic_locked']
        for acct,row in y['registered_asset_accounting'].items():
            for k,v in row['closing_policy_allocation'].items():assets[k]=assets.get(k,Z)+v
        total=sum(assets.values(),Z)
        if total:
            weights=[v/total for k,v in assets.items() if REGISTRY[k].equity_like]
            maxeq=max(maxeq,sum(weights,Z));maxsingle=max(maxsingle,max(weights,default=Z))
    financial=report['status']=='feasible';policy=financial and maxeq<=cap['maximum_equity_like_weight']+D('1e-12') and maxsingle<=cap['maximum_single_equity_like_weight']+D('1e-12')
    property_year=report['rental_property']['acquisition_year'] if report['rental_property'] else None
    return PathOutcome(id=id,status='valid',wealth=report['after_tax_wealth_real'],taxes=report['income_tax_pv'],financial_success=financial,policy_success=policy,property_acquired=property_year is not None,property_year=property_year,credit_draw=report['secured_credit_cumulative_draw'],max_financial_equity_weight=maxeq,max_single_equity_weight=maxsingle,unmet_expenses=sum((y['unmet_expenses'] for y in report['annual']),Z),debt_shortfall=sum((y['required_debt_shortfall'] for y in report['annual']),Z),reserve_shortfall=sum((y['reserve_shortfall'] for y in report['annual']),Z),max_property_share=max((y['financing'].get('rental_share_of_assets',Z) for y in report['annual']),default=Z),max_combined_ltv=max((y['financing'].get('credit_combined_ltv') or Z for y in report['annual']),default=Z),rrif_shortfall=report['rrif_minimum_shortfall'],elapsed_years=report['years'])


def evaluate_bank(q,opening,target,registered,plan,bank):
    if bank.manifest.get('client_profile_digest')!=_hash(q.retirement.source.client_profile.model_dump(mode='json')) or bank.manifest.get('retirement_age')!=q.retirement.retirement_age:raise ValueError('bank must match frozen opening profile and retirement age')
    if any(a.geometric_return!=bank.manifest['forward_anchors'][k] for k,a in plan.extra_assets.items()):raise ValueError('candidate forward returns differ from common scenario bank')
    if any(tuple(y.year for y in path.years)!=tuple(range(2026,q.retirement.last_year+1)) for path in bank.paths):raise ValueError('scenario bank horizon differs from request')
    if plan.financing.rental and plan.financing.rental.appreciation!=D(bank.manifest['spec']['rental_forward_appreciation']):raise ValueError('rental forward assumption differs from common scenario bank')
    if any(path.path.assumptions!=q.retirement.source.economic_path.assumptions for path in bank.paths):raise ValueError('scenario bank economic assumptions differ from request')
    outcomes=[]
    for path in bank.paths:
        sq,sp,income,extra=apply_scenario(q,plan,path)
        home=q.retirement.source.client_profile.residence
        primary={y.year:max(Z,min(D('.25'),home.mortgage.renewal_rate+y.mortgage_market_quote-path.years[0].mortgage_market_quote)) for y in path.years} if home and home.mortgage else None
        try:
            report=evaluate(sq,opening,target,registered,sp,income_factors=income,extra_returns=extra,primary_renewal_rates=primary,include_risk=False)
        except ProjectionRejected as exc:
            if exc.status not in ('unsupported','unsupported_scenario'):raise
            outcomes.append(PathOutcome(path.id,'unsupported',reason=f'{exc.code}: {exc}'));continue
        except NotImplementedError as exc:
            outcomes.append(PathOutcome(path.id,'unsupported',reason=str(exc)));continue
        outcomes.append(measure(q,report,path.id))
    return aggregate(outcomes,expected_ids=tuple(p.id for p in bank.paths),target=q.retirement.wealth_target_real,minimum_success=capacity(q)['minimum_path_success'],bank_digest=bank.digest,bank_label=bank.label)


def aggregate(outcomes,*,expected_ids,target,minimum_success,bank_digest='test',bank_label='pilot'):
    outcomes=tuple(outcomes);ids=tuple(x.id for x in outcomes)
    if ids!=tuple(expected_ids) or len(set(ids))!=len(ids) or not ids:raise ArithmeticError('incomplete/duplicate/out-of-order scenario results')
    if any(x.status not in ('valid','unsupported') or (x.status=='valid' and (x.wealth is None or x.taxes is None or not x.wealth.is_finite() or not x.taxes.is_finite())) or (x.status=='unsupported' and (x.wealth is not None or x.taxes is not None or x.financial_success or x.policy_success)) or (x.policy_success and not x.financial_success) for x in outcomes):raise ArithmeticError('invalid path outcome')
    valid=[x for x in outcomes if x.status=='valid'];n=len(outcomes);s=sum(x.policy_success for x in valid);fin=sum(x.financial_success for x in valid);missing=n-len(valid)
    report=dict(bank_digest=bank_digest,bank_label=bank_label,expected_paths=n,valid_paths=len(valid),unsupported_paths=missing,financial_failures=len(valid)-fin,policy_failures=len(valid)-s,confirmed_successes=s,success_fraction_lower_bound=D(s)/D(n),success_fraction_upper_bound=D(s+missing)/D(n),minimum_success=minimum_success,outcomes=[asdict(x) for x in outcomes],objective_vector=None,validation_status='unsupported_paths' if missing else 'not_yet_classified')
    if missing:return report
    w=[x.wealth for x in valid];tax=[x.taxes for x in valid];loss=[max(Z,target-v) for v in w];mean=sum(w,Z)/n;tax_mean=sum(tax,Z)/n;tail=lower_tail(w);lo=wilson_lower(s,n)
    report.update(objective_vector=(-mean,tax_mean,-tail),mean_wealth=mean,mean_tax_pv=tax_mean,lower_tail_wealth=tail,target_shortfall_probability=D(sum(v>0 for v in loss))/D(n),target_shortfall_mean=sum(loss,Z)/n,target_shortfall_cvar=-lower_tail([-v for v in loss]),financial_success_rate=D(fin)/D(n),policy_success_rate=D(s)/D(n),success_wilson_lower_95=lo,search_feasible=D(s)/D(n)>=minimum_success,confidence_threshold_met=D(str(lo))>=minimum_success,validation_status='pilot_threshold_met' if D(str(lo))>=minimum_success else 'threshold_not_established',property_acquisition_rate=D(sum(x.property_acquired for x in valid))/D(n),property_acquisition_years=[x.property_year for x in valid if x.property_acquired],credit_draw_rate=D(sum(x.credit_draw>0 for x in valid))/D(n),mean_credit_draw=sum((x.credit_draw for x in valid),Z)/n)
    return report
