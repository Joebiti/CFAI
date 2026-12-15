"""C path adapter: B.1 household settlement with execution identity for dedup.
No changes to frozen B.1, and no catching of unexpected programming exceptions.
"""
from dataclasses import dataclass,asdict
from decimal import Decimal as D
from cfai.projection import ProjectionRejected,_hash
from .release_c3 import evaluate
from .performance_c2 import accelerated
from .scenarios_b1 import apply_scenario
from .risk_b1 import PathOutcome,measure,aggregate
from .preferences import capacity
from .release_a import Z

@dataclass(frozen=True)
class OutcomeC1(PathOutcome):
    credit_draw_year:int|None=None
    execution_digest:str|None=None
    transaction_costs_nominal:D=Z
    terminal_transaction_costs_nominal:D=Z


def evaluate_bank_c3(q,opening,target,registered,plan,bank,*,cost_bps=0,extended_costs=True):
    with accelerated():
        return _evaluate(q,opening,target,registered,plan,bank,cost_bps=cost_bps,extended_costs=extended_costs)

def _evaluate(q,opening,target,registered,plan,bank,*,cost_bps=0,extended_costs=True):
    if bank.manifest.get('client_profile_digest')!=_hash(q.retirement.source.client_profile.model_dump(mode='json')) or bank.manifest.get('retirement_age')!=q.retirement.retirement_age:raise ValueError('bank must match frozen opening profile and retirement age')
    if any(a.geometric_return!=bank.manifest['forward_anchors'][k] for k,a in plan.extra_assets.items()):raise ValueError('candidate forward returns differ from common scenario bank')
    if any(tuple(y.year for y in p.years)!=tuple(range(2026,q.retirement.last_year+1)) for p in bank.paths):raise ValueError('scenario bank horizon differs from request')
    if plan.financing.rental and plan.financing.rental.appreciation!=D(bank.manifest['spec']['rental_forward_appreciation']):raise ValueError('rental forward assumption differs from common scenario bank')
    if any(p.path.assumptions!=q.retirement.source.economic_path.assumptions for p in bank.paths):raise ValueError('scenario bank economic assumptions differ from request')
    outcomes=[]
    for path in bank.paths:
        sq,sp,income,extra=apply_scenario(q,plan,path);home=q.retirement.source.client_profile.residence
        primary={y.year:max(Z,min(D('.25'),home.mortgage.renewal_rate+y.mortgage_market_quote-path.years[0].mortgage_market_quote)) for y in path.years} if home and home.mortgage else None
        try:report=evaluate(sq,opening,target,registered,sp,income_factors=income,extra_returns=extra,primary_renewal_rates=primary,include_risk=False,cost_bps=cost_bps,compact=True,extended_costs=extended_costs)
        except ProjectionRejected as exc:
            if exc.status not in ('unsupported','unsupported_scenario'):raise
            outcomes.append(OutcomeC1(path.id,'unsupported',reason=f'{exc.code}: {exc}'));continue
        except NotImplementedError as exc:
            outcomes.append(OutcomeC1(path.id,'unsupported',reason=str(exc)));continue
        rows=report['annual'];draw_years=[r['year'] for r in rows if r['financing'].get('credit_draw',Z)>0]
        if len(draw_years)>1:raise ArithmeticError('single-draw contract violated')
        execution=[{k:r[k] for k in ('year','cash','property_earmarked_cash','registered','registered_asset_accounting','registered_transactions','taxable','investment_steps','gic_contracts','debt_balances','income_tax','unmet_expenses','required_debt_shortfall')}|{'property_purchase':r['financing'].get('property_purchase'),'credit_draw':r['financing'].get('credit_draw',Z)} for r in rows]
        outcomes.append(OutcomeC1(**asdict(measure(q,report,path.id)),credit_draw_year=draw_years[0] if draw_years else None,execution_digest=_hash(execution),transaction_costs_nominal=sum((r['capital']['taxable_transaction_costs']['purchase']+r['capital']['taxable_transaction_costs']['sale'] for r in rows),Z),terminal_transaction_costs_nominal=report['terminal_taxable_disposition_fee']))
    return aggregate_c(outcomes,expected_ids=tuple(p.id for p in bank.paths),target=q.retirement.wealth_target_real,minimum_success=capacity(q)['minimum_path_success'],bank_digest=bank.digest,bank_label=bank.label)


def aggregate_c(outcomes,**kw):
    result=aggregate(outcomes,**kw);result['credit_draw_years']=[x.credit_draw_year for x in outcomes if x.credit_draw_year is not None]
    result['actual_execution_scope']='annual realized account holdings, cash, investment steps, contributions, GIC contracts and debt; exact hash on common paths; no approximate clustering'
    return result
