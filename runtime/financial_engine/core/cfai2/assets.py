"""Phase 4A: distinct synthetic instrument accounting and household bridge.
Only six baseline factors have enabled execution. Annual cash-flow rebalancing,
not security-level trading. No real-holding loss attestations inferred.
"""
from dataclasses import dataclass, replace, fields, asdict
from decimal import Decimal as D, localcontext, ROUND_DOWN
from pathlib import Path
import json
import numpy as np
from cfai.investments import Position, Distributions, InvestmentStep, investment_step, aggregate_income, money, Z
from cfai.ledger import cents
from cfai.annual_state import _annual_step
from cfai.parameters import ParameterProvider, load_parameters
from cfai.lifecycle import project_lifecycle
from cfai.projection import _preflight, DECIMAL_CONTEXT
from cfai.terminal import terminal_liquidation, TerminalUnsupported
from cfai.objectives import lifetime_metrics
from .preferences import BASE_ASSETS, REGISTRY, InvestmentRequest, capacity, eligibility
from .portfolio import baseline_calibration, empirical_tail
from cfai.scenarios import RiskSpec
ONE=D(1)
SYNTHETIC_POLICY='fictional_distinct_pools_dec31_no_external_identical_acquisitions'

def weights_check(weights, ids):
    if not weights or set(weights)-set(ids) or any(not isinstance(v,D) or not v.is_finite() or v<0 or v>1 for v in weights.values()) or sum(weights.values(),Z)!=ONE:
        raise ValueError('weights must be permitted finite Decimal shares totaling exactly one')
    return dict(sorted(weights.items()))

def split(total, weights):
    """Largest-remainder cent allocation, deterministic ties by ID."""
    money(total); w=weights_check(weights,weights)
    raw={k:total*v for k,v in w.items()}; out={k:v.quantize(D('.01'),rounding=ROUND_DOWN) for k,v in raw.items()}
    rem=int((total-sum(out.values(),Z))*100)
    for k in sorted(w,key=lambda k:(-(raw[k]-out[k]),k))[:rem]:out[k]+=D('.01')
    if sum(out.values(),Z)!=total:raise ArithmeticError('split does not reconcile')
    return out

@dataclass(frozen=True)
class Market:
    total_return: D
    fee: D=Z
    distributions: Distributions=Distributions()
    def __post_init__(self):
        if not isinstance(self.distributions,Distributions) or any(not isinstance(x,D) or not x.is_finite() for x in (self.total_return,self.fee)) or self.total_return< -ONE or not Z<=self.fee<=ONE or self.total_return-self.fee< -ONE:raise ValueError('invalid market inputs')

@dataclass(frozen=True)
class Settlement:
    holdings: dict
    steps: dict
    aggregate: InvestmentStep

class Adapter:
    def __init__(self, opening, markets, target, *, policy):
        if policy!=SYNTHETIC_POLICY:raise ValueError('explicit fictional loss calendar required')
        if not opening or set(opening)!=set(markets) or set(opening)-set(BASE_ASSETS) or any(type(v) is not Position for v in opening.values()):raise ValueError('explicit matching supported opening pools and market inputs required')
        self.opening=dict(sorted(opening.items())); self.markets=dict(markets); self.target=weights_check(target,opening);self.marks={};self.prices={}
        for k,p in self.opening.items():
            m=markets[k];marked=cents(p.value*(ONE+m.total_return-m.fee))-m.distributions.total
            if marked<0 or (not p.value and m.distributions.total):raise ValueError('distributions exceed total return or no opening assets')
            if not marked and (p.value or p.acb):raise ValueError('unpriced instrument unsupported')
            self.marks[k]=marked
            with localcontext() as c:
                c.prec=40;self.prices[k]=marked/p.value-ONE if p.value else Z
    @property
    def sale_capacity(self):return sum(self.marks.values(),Z)
    def _orders(self,sale,purchase):
        money(sale,purchase)
        if sale and purchase:raise ValueError('cash-flow bridge does not sell and buy in same settlement')
        if sale>self.sale_capacity:raise ValueError('sale exceeds holdings')
        goal=split(self.sale_capacity-sale+purchase,self.target)
        buys=dict.fromkeys(self.opening,Z); sells=dict.fromkeys(self.opening,Z)
        remaining=sale or purchase
        # Allocate toward targets (including liquidation of assets with zero target).
        delta={k:(self.marks[k]-goal.get(k,Z) if sale else goal.get(k,Z)-self.marks[k]) for k in self.opening}
        for k in sorted(delta,key=lambda k:(-delta[k],k)):
            v=min(remaining,max(Z,delta[k]));(sells if sale else buys)[k]=v;remaining-=v
        if remaining:raise ArithmeticError('unallocated transactions')
        return sells,buys
    def settle(self,*,sale=Z,purchase=Z):
        sells,buys=self._orders(sale,purchase); result={}
        for k,p in self.opening.items():
            # All pools are fictional distinct instruments, no affiliated or
            # identical registered acquisitions, settlements >30 days apart.
            # The cash-flow algorithm never repurchases on a loss-sale date.
            result[k]=investment_step(p,price_return=self.prices[k],distributions=self.markets[k].distributions,sale=sells[k],purchase=buys[k],loss_eligible=True)
        closing={k:v.closing for k,v in result.items()}; total=lambda name:sum((getattr(v,name) for v in result.values()),Z)
        agg=InvestmentStep(Position(sum((p.value for p in closing.values()),Z),sum((p.acb for p in closing.values()),Z)),aggregate_income(*(v.income for v in result.values())),*(total(n) for n in ('price_change','distributions','reinvested','purchase','sale','sale_fee','acb_sold','roc_gain')))
        if agg.cash_flow!=sum((v.cash_flow for v in result.values()),Z) or agg.closing.value!=sum((p.value for p in self.opening.values()),Z)+agg.price_change-sale+purchase:raise ArithmeticError('instrument bridge mismatch')
        return Settlement(closing,result,agg)
    def evaluate(self,*,sale=Z,purchase=Z):return self.settle(sale=sale,purchase=purchase).aggregate

def baseline_market(path,year,opening):
    a=path.assumptions; y=path.at(year); out={}
    for k,p in opening.items():
        f=REGISTRY[k].factor; rate=getattr(y.returns,f); yield_=a.cash_yield if f=='short_term' else getattr(a.yields,f)
        # Cash inside an investment account uses the short-term scenario return,
        # not household cash interest; distributions are carved out of total return.
        name='interest' if k in ('INV01','INV15') else 'eligible_dividends' if k=='INV05' else 'foreign_income'
        out[k]=Market(rate,a.taxable_fee,Distributions(**{name:cents(p.value*yield_)}))
    return out

def target_risk(q, targets, *, n=1024, seed=3374):
    """One-year nominal pre-fee portfolio metrics, not household failure risk."""
    risk_file=Path(__file__).resolve().parents[3]/'examples/fp_canada_risk_20y_2026.json'
    risk=RiskSpec.from_mapping(json.loads(risk_file.read_text(encoding='utf-8')))
    c=baseline_calibration(q,risk); mu,cov,_,_=c.moments(); samples=c.samples(n,seed)
    reports={}
    for label,weights in targets.items():
        w=np.array([float(weights.get(k,Z)) for k in c.ids]);loss=-(samples@w)
        reports[label]=dict(expected_nominal_return=float(mu@w),annual_volatility=float(np.sqrt(max(0,w@cov@w))),var95_loss=float(np.quantile(loss,.95,method='inverted_cdf')),cvar95_loss=empirical_tail(loss),probability_negative_return=float(np.mean(loss>0)))
    return dict(scope='one_year_nominal_pre_fee_target_portfolio_not_household_risk',seed=seed,samples=n,calibration_digest=c.digest,asset_risk={a.opportunity_id:dict(annual_volatility=a.volatility,risk_factors=REGISTRY[a.opportunity_id].risk_factors,cvar95_loss=empirical_tail(-samples[:,i])) for i,a in enumerate(c.assets)},portfolios=reports)

def evaluate_household(q:InvestmentRequest,opening:dict,target:dict,registered_target:dict,*,policy:str):
    """Restricted deterministic Phase 4 integration. Common registered mix;
    taxable positions separately tracked. Explicit opening synthetic holdings.
    Final-year taxable cash retained per Phase 1 convention.
    """
    if policy!=SYNTHETIC_POLICY or not q.preferences.confirmed or q.preferences.investment_style=='active':raise ValueError('confirmed passive/no-preference fictional policy required')
    eligible=eligibility(q)['opportunities']; allowed=[k for k in BASE_ASSETS if eligible[k]['status']=='explore']; cap=capacity(q)
    def checked(w):
        w=weights_check(w,allowed)
        if sum((v for k,v in w.items() if REGISTRY[k].equity_like),Z)>cap['maximum_equity_like_weight'] or any(v>cap['maximum_single_equity_like_weight'] for k,v in w.items() if REGISTRY[k].equity_like):raise ValueError('portfolio violates profile limits')
        return w
    target=checked(target);registered_target=checked(registered_target)
    r=q.retirement.adapt();p=r.client_profile; s=r.strategy; a=p.accounts; pp=ParameterProvider(r.financial_parameters);_preflight(r,pp)
    if set(opening)-set(BASE_ASSETS) or any(type(v) is not Position for v in opening.values()):raise ValueError('unsupported opening pool')
    portfolio={k:opening.get(k,Position(Z,Z)) for k in BASE_ASSETS}
    if sum((v.value for v in portfolio.values()),Z)!=a.taxable or sum((v.acb for v in portfolio.values()),Z)!=a.taxable_acb:raise ValueError('opening holdings must reconcile to profile value and ACB')
    accounts=set(q.preferences.permitted_accounts)
    if any(getattr(s,k+'_share') and k not in accounts for k in ('rrsp','tfsa','fhsa')) or (s.taxable_surplus_share and 'taxable' not in accounts) or (s.fhsa_rrsp_transfer_target and 'fhsa' not in accounts):raise ValueError('strategy contributes to excluded account')
    if s.debt_surplus_share and 'INV14' not in q.preferences.permitted_opportunities:raise ValueError('debt repayment opportunity excluded')
    trace=[]; path=r.economic_path
    def annual(state,x,annual_policy,eq):
        nonlocal portfolio
        y=state.registered.year; econ=path.assumptions
        reg_return=sum((v*getattr(path.at(y).returns,REGISTRY[k].factor) for k,v in registered_target.items()),Z)-econ.registered_fee
        reserve=max(x.cash_reserve,cents(path.nominal(cents(cap['required_opening_reserve']),y)))
        x=replace(x,registered_return=reg_return,other_cash_income=x.other_cash_income+cents(state.cash*econ.cash_yield),cash_reserve=reserve,economic_digest=path.digest)
        if y==q.retirement.last_year:annual_policy=replace(annual_policy,taxable_surplus_share=Z)
        adapter=Adapter(portfolio,baseline_market(path,y,portfolio),target,policy=policy)
        if x.next_limits!=pp.limits(y+1) or x.foreign_withholding_rate is not None:raise ValueError('unsupported annual parameter or withholding assumptions')
        with pp.activate(y) as snapshot:
            if D(load_parameters('investment',y)['capital_gain_inclusion'])!=D('.5'):raise NotImplementedError('constant inclusion required')
            result=_annual_step(state,x,annual_policy,_taxable_adapter=adapter)
            result=replace(result,parameter_digest=snapshot.digest,parameter_status=snapshot.status,economic_digest=path.digest,gains_method=x.gains_method)
        committed=adapter.settle(sale=result.gross_taxable_sale,purchase=result.investment_result.purchase)
        if committed.aggregate!=result.investment_result or committed.aggregate.closing!=result.closing.taxable:raise ArithmeticError('annual commit mismatch')
        portfolio=committed.holdings;trace.append(committed);return result
    with localcontext(DECIMAL_CONTEXT):
        rows=project_lifecycle(p,s,r.context,path,pp,end_age=r.horizon_age,_synthetic_settle=annual)
        if len(rows)!=q.retirement.years or not all(row.working for row in rows) or rows[-1].year!=q.retirement.last_year:raise ArithmeticError('invalid projection chronology')
        for row in rows:
            if row.annual.reconciliation_error or row.annual.cash_reconciliation_error:raise ArithmeticError('household bridge mismatch')
        for k,position in portfolio.items():
            if position.value<position.acb and trace[-1].steps[k].purchase:raise TerminalUnsupported('same-day loss acquisition')
        terminal=terminal_liquidation(rows[-1].annual,pp,loss_sale_confirmed=True)
        metrics=lifetime_metrics(r,rows,terminal)
        if metrics.amt_flags:raise TerminalUnsupported('unmodeled AMT')
        last=rows[-1].annual.closing; wealth=path.real_closing(terminal.after_tax_net_worth,rows[-1].year)
        return dict(scope='phase4a_deterministic_synthetic_household_not_optimized',status='feasible' if all(row.annual.fully_funded and not row.annual.reserve_shortfall for row in rows) else 'financially_infeasible',years=len(rows),retirement_age=q.retirement.retirement_age,after_tax_wealth_real=wealth,market_net_worth_nominal=last.comprehensive_net_worth,income_tax_pv=metrics.income_tax_pv,terminal_incremental_income_tax=terminal.incremental_income_tax,registered_target=registered_target,taxable_target=target,target_risk=target_risk(q,{'taxable':target,'registered':registered_target}),risk_constraint_scope='target_weights_only_existing_taxable_holdings_may_drift',asset_risk_factors={k:REGISTRY[k].risk_factors for k in set(target)|set(registered_target)|{k for k,v in opening.items() if v.value}},closing_holdings={k:asdict(v) for k,v in portfolio.items()},annual=[dict(year=row.year,cash=row.annual.closing.cash,registered={k:getattr(row.annual.closing.registered,k) for k in ('rrsp','tfsa','fhsa','rrif')},taxable={k:asdict(v) for k,v in t.holdings.items()},taxable_income=asdict(t.aggregate.income),taxable_purchase=t.aggregate.purchase,taxable_sale=t.aggregate.sale,assessed_income_tax=row.annual.tax.total_income_tax,cash_error=row.annual.cash_reconciliation_error,wealth_error=row.annual.reconciliation_error) for row,t in zip(rows,trace)])
