"""Unified Release A deterministic household engine; original releases frozen.
All cash, debt and taxable principal use the existing annual balance sheet.
No direct property purchase or new borrowing in this release.
"""
from dataclasses import dataclass, asdict, replace, fields
from decimal import Decimal as D, localcontext
from pathlib import Path
import json
import numpy as np
from pydantic import Field, model_validator
from cfai.investments import Position, Distributions, InvestmentStep, InvestmentIncome, investment_step, aggregate_income, UnsupportedLossSale
from cfai.ledger import cents
from cfai.registered import rrif_factor
from cfai.investments import money
from cfai.parameters import ParameterProvider, load_parameters
from cfai.lifecycle import project_lifecycle
from cfai.projection import _preflight, DECIMAL_CONTEXT, _hash
from cfai.terminal import TerminalUnsupported
from .terminal_a import terminal_value
from cfai.objectives import lifetime_metrics
from cfai.scenarios import RiskSpec
from .preferences import Contract, InvestmentRequest, REGISTRY, BASE_ASSETS, capacity, eligibility
from .portfolio import Calibration, AssetCalibration, baseline_calibration, empirical_tail
from .assets import weights_check, split, Market, Adapter, SYNTHETIC_POLICY, baseline_market
from .accounts4b import REGISTERED, account_marks
from .gic4b import GIC
from .annual_a import _annual_step
Z=D(0); ONE=D(1)
EXTRA=('INV03','INV04','INV09','INV10','INV11')
RISK_FILE=Path(__file__).resolve().parents[3]/'examples/fp_canada_risk_20y_2026.json'
ROOT=Path(__file__).resolve().parents[4]

class Shares(Contract):
    rrsp:D=Z; tfsa:D=Z; fhsa:D=Z; taxable:D=Z; gic:D=Z; property:D=Z; debt:D=Z; cash:D=ONE
    @model_validator(mode='after')
    def valid(self):
        weights_check(self.model_dump(),type(self).model_fields.keys());return self
    def residual(self,amount):
        w={k:getattr(self,k) for k in ('taxable','gic','property','debt','cash')}
        total=sum(w.values(),Z)
        if not total:return dict(taxable=Z,gic=Z,property=Z,debt=Z,cash=amount)
        # Allocate arbitrary rational shares without Decimal division sum drift.
        return proportional(amount,w)

class OpeningShares(Contract):
    taxable:D=Z; gic:D=Z; property:D=Z; cash:D=ONE
    @model_validator(mode='after')
    def valid(self):weights_check(self.model_dump(),type(self).model_fields.keys());return self

class GICTerms(Contract):
    term_years:int
    annual_rate:D
    source:str=Field(min_length=1)
    @model_validator(mode='after')
    def valid(self):GIC(D(1),self.annual_rate,2026,self.term_years);return self

class ExistingGIC(Contract):
    principal:D
    annual_rate:D
    purchase_year:int
    term_years:int
    source:str=Field(min_length=1)
    @model_validator(mode='after')
    def valid(self):
        g=self.contract()
        if g.purchase_year>=2026 or g.maturity_year<2026:raise ValueError('existing GIC must be outstanding at start of 2026')
        return self
    def contract(self):return GIC(self.principal,self.annual_rate,self.purchase_year,self.term_years)

class DistributionRates(Contract):
    interest:D=Z; eligible_dividends:D=Z; noneligible_dividends:D=Z; foreign_income:D=Z
    capital_gain_distributions:D=Z; return_of_capital:D=Z; reinvested:D=Z
    @model_validator(mode='after')
    def valid(self):
        vals=self.model_dump();r=vals.pop('reinvested')
        if any(not v.is_finite() or not Z<=v<=ONE for v in (*vals.values(),r)) or r>sum(vals.values(),Z) or sum(vals.values(),Z)>ONE:raise ValueError('invalid explicit distribution rates')
        return self
    def amounts(self,value):
        vals=self.model_dump();r=vals.pop('reinvested');d=Distributions(**{k:cents(value*v) for k,v in vals.items()})
        return d,min(d.total,cents(value*r))
    @property
    def yield_total(self):return sum((getattr(self,f.name) for f in fields(Distributions)),Z)

class ForwardAsset(Contract):
    geometric_return:D
    distributions:DistributionRates
    assumption_rationale:str=Field(min_length=1)
    @model_validator(mode='after')
    def valid(self):
        if not self.geometric_return.is_finite() or not -ONE<self.geometric_return<=ONE:raise ValueError('invalid forward return')
        return self

class Policy(Contract):
    annual:Shares
    opening:OpeningShares=Field(default_factory=OpeningShares)
    by_year:dict[int,Shares]=Field(default_factory=dict)
    taxable_targets_by_year:dict[int,dict[str,D]]=Field(default_factory=dict)
    registered_targets_by_year:dict[int,dict[str,dict[str,D]]]=Field(default_factory=dict)
    opening_gics:tuple[ExistingGIC,...]=()
    gic_terms:GICTerms|None=None
    gic_terms_by_year:dict[int,GICTerms]=Field(default_factory=dict)
    rebalance:bool=False
    # No automatic activation on the basis of historical returns alone.
    extra_assets:dict[str,ForwardAsset]=Field(default_factory=dict)
    acknowledge_provisional_calibration:bool=False
    @model_validator(mode='after')
    def valid(self):
        if set(self.extra_assets)-set(EXTRA) or (self.extra_assets and not self.acknowledge_provisional_calibration):raise ValueError('explicit opt-in and forward assumptions required for additional assets')
        if any(s.gic for s in (self.opening,self.annual,*self.by_year.values())) and self.gic_terms is None:raise ValueError('GIC purchase requires explicit terms')
        return self

def proportional(amount,weights):
    money(amount); total=sum(weights.values(),Z)
    if total<=0:raise ValueError('positive allocation mass required')
    # Use largest remainder directly on raw cents; never normalize rounded shares.
    raw={k:amount*v/total for k,v in weights.items()};out={k:v.quantize(D('.01'),rounding='ROUND_DOWN') for k,v in raw.items()}
    remaining=int((amount-sum(out.values(),Z))*100)
    for k in sorted(weights,key=lambda k:(-(raw[k]-out[k]),k))[:remaining]:out[k]+=D('.01')
    if sum(out.values(),Z)!=amount:raise ArithmeticError('allocation rounding')
    return out

def calibration(q,policy):
    baseline=baseline_calibration(q,RiskSpec.from_mapping(json.loads(RISK_FILE.read_text())))
    if not policy.extra_assets:return baseline
    # Same-window standardized Ledoit-Wolf matrix from the recovered 2016–25
    # evidence. Conditional research calibration, not a verified long-run forecast.
    import csv
    order=next(csv.reader((ROOT/'phase4_evidence/aligned_annual_returns_2016_2025.csv').open()))[1:]
    full=np.array(json.loads((ROOT/'phase4b_evidence/covariance_sensitivity.json').read_text())['regularized_covariance'])
    ids=tuple(BASE_ASSETS)+tuple(k for k in EXTRA if k in policy.extra_assets)
    idx=[order.index(k) for k in ids];cov=full[np.ix_(idx,idx)];sd=np.sqrt(np.diag(cov));corr=cov/np.outer(sd,sd);np.fill_diagonal(corr,1.)
    base={a.opportunity_id:a for a in baseline.assets}; rows=[]
    for k,v in zip(ids,sd):
        if k in base:rows.append(base[k].model_copy(update={'volatility':float(v),'source':base[k].source+'; conditional common-window shrinkage'}))
        else:
            a=policy.extra_assets[k];rows.append(AssetCalibration(opportunity_id=k,geometric_return=float(a.geometric_return),volatility=float(v),distribution_yield=float(a.distributions.yield_total),source=a.assumption_rationale,source_date='explicit scenario; risk 2016–2025'))
    return Calibration(status='provisional',correlation_source='Phase 4B standardized Ledoit-Wolf 2016–2025; 10 observations; conditional research only',assets=tuple(rows),correlation=tuple(tuple(float(x) for x in row) for row in corr))

@dataclass(frozen=True)
class Commit:
    holdings:dict
    steps:dict
    gics:tuple[GIC,...]
    aggregate:InvestmentStep
    gic_interest:D
    gic_maturity:D
    rebalance_sale:D
    rebalance_purchase:D

class LiquidAdapter(Adapter):
    """Generalized liquid pool adapter; preserve base cash-flow ordering."""
    def __init__(self,opening,markets,target,reinvested,*,policy):
        if policy!=SYNTHETIC_POLICY or set(opening)!=set(markets) or set(opening)!=set(reinvested):raise ValueError('explicit matching holdings and market inputs required')
        self.opening=dict(sorted(opening.items()));self.markets=markets;self.target=weights_check(target,opening);self.reinvested=reinvested;self.marks={};self.prices={}
        for k,p in self.opening.items():
            m=markets[k];marked=cents(p.value*(ONE+m.total_return-m.fee))-m.distributions.total
            if marked<0 or (not marked and (p.value or p.acb)) or not Z<=reinvested[k]<=m.distributions.total:raise ValueError('unsupported unpriced pool or distribution')
            self.marks[k]=marked
            with localcontext() as c:
                c.prec=40;self.prices[k]=marked/p.value-ONE if p.value else Z
    def orders(self,sale,purchase,rebalance):
        if not rebalance:
            # After obligatory reinvestments, measure targets on closing positions;
            # sales cannot consume same-day reinvested units.
            if sale>self.sale_capacity or sale and purchase:raise ValueError('invalid net trade')
            marks={k:v+self.reinvested[k] for k,v in self.marks.items()};goal=split(sum(marks.values(),Z)-sale+purchase,self.target)
            sells=dict.fromkeys(marks,Z);buys=dict.fromkeys(marks,Z);rem=sale or purchase
            delta={k:(marks[k]-goal.get(k,Z) if sale else goal.get(k,Z)-marks[k]) for k in marks}
            for k in sorted(delta,key=lambda k:(-delta[k],k)):
                v=min(rem,max(Z,delta[k]),self.marks[k] if sale else rem);(sells if sale else buys)[k]=v;rem-=v
            # Underweight assets can still be sold when necessary; do not strand liquidity.
            if sale and rem:
                for k in sorted(marks):
                    v=min(rem,self.marks[k]-sells[k]);sells[k]+=v;rem-=v
            if rem:raise ArithmeticError('unallocated liquid trades')
            return sells,buys
        if sale:raise ValueError('discretionary rebalance never accompanies emergency sale')
        marks={k:v+self.reinvested[k] for k,v in self.marks.items()};goal=split(sum(marks.values(),Z),self.target)
        sells={k:max(Z,marks[k]-goal.get(k,Z)) for k in marks};buys={k:max(Z,goal.get(k,Z)-marks[k]) for k in marks}
        if any(sells[k]>self.marks[k] for k in marks):raise UnsupportedLossSale('rebalance requires same-day reinvested units')
        if purchase:
            # Do not repurchase any sold instrument in this settlement. Retain target
            # proportions among remaining eligible destinations; if none, defer rebalance.
            allowed={k:v for k,v in self.target.items() if v and not sells[k]}
            if not allowed:raise UnsupportedLossSale('no non-sold destination for surplus')
            for k,v in proportional(purchase,allowed).items():buys[k]+=v
        return sells,buys

class HouseholdAdapter:
    def __init__(self,liquid,gics,year,terms,rebalance=False):
        self.liquid=liquid;self.gics=gics;self.year=year;self.terms=terms;self.rebalance=rebalance
        if any(g.maturity_year<year or g.purchase_year>=year for g in gics):raise ValueError('invalid opening GIC chronology')
    @property
    def sale_capacity(self):return Z if self.rebalance else self.liquid.sale_capacity
    def settle(self,*,sale=Z,purchase=Z,gic_purchase=Z):
        money(sale,purchase,gic_purchase)
        if sale>self.sale_capacity:raise ValueError('liquid withdrawal exceeds available balance')
        sells,buys=self.liquid.orders(sale,purchase,self.rebalance);steps={}
        for k,p in self.liquid.opening.items():
            steps[k]=investment_step(p,price_return=self.liquid.prices[k],distributions=self.liquid.markets[k].distributions,reinvest=self.liquid.reinvested[k],sale=sells[k],purchase=buys[k],loss_eligible=True)
        payments=[g.payment(self.year) for g in self.gics];interest=sum((p['interest'] for p in payments),Z);maturity=sum((p['principal_returned'] for p in payments),Z)
        locked=tuple(g for g in self.gics if g.maturity_year>self.year)
        if gic_purchase:
            if self.terms is None:raise ValueError('GIC terms required')
            locked+= (GIC(gic_purchase,self.terms.annual_rate,self.year,self.terms.term_years),)
        holdings={k:v.closing for k,v in steps.items()};principal=sum((g.principal for g in locked),Z);total=lambda name:sum((getattr(v,name) for v in steps.values()),Z)
        closing=Position(sum((v.value for v in holdings.values()),principal),sum((v.acb for v in holdings.values()),principal))
        agg=InvestmentStep(closing,aggregate_income(*(v.income for v in steps.values()),InvestmentIncome(interest=interest)),total('price_change'),total('distributions')+interest,total('reinvested'),total('purchase')+gic_purchase,total('sale')+maturity,total('sale_fee'),total('acb_sold')+maturity,total('roc_gain'))
        before=sum((v.value for v in self.liquid.opening.values()),sum((g.principal for g in self.gics),Z))
        if agg.closing.value!=before+agg.price_change-agg.sale+agg.purchase+agg.reinvested or agg.cash_flow!=sum((v.cash_flow for v in steps.values()),Z)+interest+maturity-gic_purchase:raise ArithmeticError('combined investment bridge')
        return Commit(holdings,steps,locked,agg,interest,maturity,total('sale')-sale,total('purchase')-purchase)
    def evaluate(self,*,sale=Z,purchase=Z,gic_purchase=Z):return self.settle(sale=sale,purchase=purchase,gic_purchase=gic_purchase).aggregate


def risk_report(cal,targets,n=1024,seed=3374):
    mu,cov,_,_=cal.moments();samples=cal.samples(n,seed);out={}
    for name,w in targets.items():
        a=np.array([float(w.get(k,Z)) for k in cal.ids]);loss=-(samples@a)
        out[name]=dict(expected_nominal_return=float(mu@a),annual_volatility=float(np.sqrt(max(0,a@cov@a))),var95_loss=float(np.quantile(loss,.95,method='inverted_cdf')),cvar95_loss=empirical_tail(loss),probability_negative_return=float(np.mean(loss>0)))
    return dict(scope='annual_target_portfolios_pre_fee_not_household_risk',calibration_status=cal.status,calibration_digest=cal.digest,seed=seed,samples=n,portfolios=out,assets={a.opportunity_id:dict(volatility=a.volatility,expected_return=float(mu[i]),var95_loss=float(np.quantile(-samples[:,i],.95,method='inverted_cdf')),cvar95_loss=empirical_tail(-samples[:,i]),risk_factors=REGISTRY[a.opportunity_id].risk_factors) for i,a in enumerate(cal.assets)})


def evaluate(q:InvestmentRequest,opening:dict,target:dict,registered_targets:dict,plan:Policy,*,policy=SYNTHETIC_POLICY,extra_returns=None):
    if policy!=SYNTHETIC_POLICY or not q.preferences.confirmed or q.preferences.investment_style=='active':raise ValueError('confirmed fictional passive/no-preference policy required')
    r=q.retirement.adapt();p=r.client_profile;path=r.economic_path;pp=ParameterProvider(r.financial_parameters);_preflight(r,pp)
    cal=calibration(q,plan);ids=cal.ids;eligible=eligibility(q,ids)['opportunities'];cap=capacity(q);allowed=[k for k in ids if eligible[k]['status']=='explore']
    def checked(w):
        w=weights_check(w,allowed)
        if sum((v for k,v in w.items() if REGISTRY[k].equity_like),Z)>cap['maximum_equity_like_weight'] or any(v>cap['maximum_single_equity_like_weight'] for k,v in w.items() if REGISTRY[k].equity_like):raise ValueError('portfolio violates profile limits')
        return w
    target=checked(target)
    if set(registered_targets)!=set(REGISTERED):raise ValueError('four registered target policies required')
    registered_targets={k:checked(w) for k,w in registered_targets.items()}
    if set(opening)-set(ids) or any(type(v) is not Position for v in opening.values()):raise ValueError('unsupported opening holdings')
    portfolio={k:opening.get(k,Position(Z,Z)) for k in ids};a=p.accounts
    existing=tuple(g.contract() for g in plan.opening_gics);existing_principal=sum((g.principal for g in existing),Z)
    if sum((v.value for v in portfolio.values()),existing_principal)!=a.taxable or sum((v.acb for v in portfolio.values()),existing_principal)!=a.taxable_acb:raise ValueError('opening holdings and ACB mismatch')
    if any(y<2026 or y>q.retirement.last_year for y in (*plan.by_year,*plan.gic_terms_by_year,*plan.taxable_targets_by_year,*plan.registered_targets_by_year)):raise ValueError('allocation override outside projection')
    taxable_schedule={y:checked(w) for y,w in plan.taxable_targets_by_year.items()}
    registered_schedule={}
    for y,targets in plan.registered_targets_by_year.items():
        if set(targets)!=set(REGISTERED):raise ValueError('annual override requires four registered account policies')
        registered_schedule[y]={k:checked(w) for k,w in targets.items()}
    permitted=set(q.preferences.permitted_accounts)
    for shares in (plan.annual,*plan.by_year.values(),plan.opening):
        if any(getattr(shares,k,Z) and k not in permitted for k in ('rrsp','tfsa','fhsa','taxable')):raise ValueError('allocation to excluded account')
        if shares.gic and ('INV02' not in q.preferences.permitted_opportunities or 'taxable' not in permitted):raise ValueError('GIC requires permitted taxable account and opportunity')
        if shares.property and eligible['INV13']['status']!='conditional':raise ValueError('property savings not eligible')
        if getattr(shares,'debt',Z) and eligible['INV14']['status']!='conditional':raise ValueError('extra debt not eligible')
    if r.strategy.fhsa_rrsp_transfer_target and 'fhsa' not in permitted:raise ValueError('excluded FHSA transfer')
    # Explicit extra scenario returns are known only by the evaluator, never used in the policy.
    if extra_returns is not None:
        if set(extra_returns)!=set(range(2026,q.retirement.last_year+1)) or any(set(v)!=set(plan.extra_assets) for v in extra_returns.values()):raise ValueError('extra returns must cover every year and activated asset')
        if any(not isinstance(v,D) or not v.is_finite() or v< -ONE for d in extra_returns.values() for v in d.values()):raise ValueError('invalid scenario return')
    trace=[];gics=existing;earmark=Z;opening_journal={}
    def annual(state,x,old_policy,eq):
        nonlocal portfolio,gics,earmark,opening_journal
        y=state.registered.year;econ=path.assumptions
        active_target=taxable_schedule.get(y,target);active_registered=registered_schedule.get(y,registered_targets)
        reserve=max(x.cash_reserve,cents(path.nominal(cents(cap['required_opening_reserve']),y)))
        if y==2026:
            original=state.comprehensive_net_worth;budget=max(Z,state.cash-reserve);alloc=split(budget,plan.opening.model_dump());earmark=alloc['property']
            if alloc['taxable']:
                # Start of first working year (before annual returns), exact purchase; no sale.
                buys=split(alloc['taxable'],active_target)
                portfolio={k:Position(v.value+buys.get(k,Z),v.acb+buys.get(k,Z)) for k,v in portfolio.items()}
            if alloc['gic']:
                terms=plan.gic_terms_by_year.get(y,plan.gic_terms)
                gics+=(GIC(alloc['gic'],terms.annual_rate,y-1,terms.term_years),)
            state=replace(state,cash=state.cash-alloc['taxable']-alloc['gic'],taxable=Position(state.taxable.value+alloc['taxable']+alloc['gic'],state.taxable.acb+alloc['taxable']+alloc['gic']))
            if state.comprehensive_net_worth!=original:raise ArithmeticError('opening wealth changed')
            opening_journal=dict(existing_locked_principal=existing_principal,available_opening_cash=budget,allocations=alloc,wealth_error=state.comprehensive_net_worth-original)
        shares=plan.by_year.get(y,plan.annual);annual_policy=replace(old_policy,rrsp_share=shares.rrsp,tfsa_share=shares.tfsa,fhsa_share=shares.fhsa,taxable_surplus_share=Z,debt_surplus_share=Z)
        rates={k:getattr(path.at(y).returns,REGISTRY[k].factor) for k in BASE_ASSETS}
        rates.update({k:(extra_returns[y][k] if extra_returns is not None else a.geometric_return) for k,a in plan.extra_assets.items()})
        returns={k:v-econ.registered_fee for k,v in rates.items()}
        def grow(account,balance):return sum(account_marks(balance,active_registered[account],returns)[1].values(),Z)
        reg=state.registered;mandatory=Z if reg.rrif_open_year is None or reg.rrif_open_year==y else cents(reg.rrif*rrif_factor(reg.rrif_age_start))
        marks={k:account_marks(getattr(reg,k)-(mandatory if k=='rrif' else Z),active_registered[k],returns) for k in REGISTERED}
        x=replace(x,registered_return=Z,other_cash_income=x.other_cash_income+cents(state.cash*econ.cash_yield),cash_reserve=reserve,economic_digest=path.digest)
        markets=baseline_market(path,y,{k:portfolio[k] for k in BASE_ASSETS});reinvest=dict.fromkeys(ids,Z)
        for k,a in plan.extra_assets.items():
            d,rr=a.distributions.amounts(portfolio[k].value);markets[k]=Market(rates[k],econ.taxable_fee,d);reinvest[k]=rr
        liq=LiquidAdapter(portfolio,markets,active_target,reinvest,policy=policy)
        if x.next_limits!=pp.limits(y+1) or x.foreign_withholding_rate is not None:raise ValueError('unsupported annual withholding/parameter assumptions')
        def solve(adapter):return _annual_step(state,x,annual_policy,_taxable_adapter=adapter,account_growth=grow,allocation=shares.residual,earmarked=earmark)
        terms=plan.gic_terms_by_year.get(y,plan.gic_terms)
        adapter=HouseholdAdapter(liq,gics,y,terms);rebalance_status='not_requested'
        with pp.activate(y) as snapshot:
            if D(load_parameters('investment',y)['capital_gain_inclusion'])!=D('.5'):raise NotImplementedError('constant inclusion required')
            result,journal=solve(adapter)
            if plan.rebalance:
                rebalance_status='deferred_financial_need'
                if not any(journal['voluntary_withdrawals'].values()) and result.fully_funded and not result.reserve_shortfall:
                    candidate=HouseholdAdapter(liq,gics,y,terms,rebalance=True)
                    try:
                        trial,j=solve(candidate)
                        if not any(j['voluntary_withdrawals'].values()) and trial.fully_funded and not trial.reserve_shortfall:
                            adapter,result,journal=candidate,trial,j;rebalance_status='executed'
                    except UnsupportedLossSale:
                        rebalance_status='deferred_same_day_loss_or_reinvestment'
            result=replace(result,parameter_digest=snapshot.digest,parameter_status=snapshot.status,economic_digest=path.digest,gains_method=x.gains_method)
        commit=adapter.settle(sale=result.gross_taxable_sale,purchase=journal['liquid_purchase'],gic_purchase=journal['gic_purchase'])
        if commit.aggregate!=result.investment_result or commit.aggregate.closing!=result.closing.taxable:raise ArithmeticError('annual commit mismatch')
        portfolio=commit.holdings;gics=commit.gics;earmark=journal['property_closing']
        if sum((sum(m[1].values(),Z)-sum(m[0].values(),Z) for m in marks.values()),Z)!=result.registered_result.investment_growth:raise ArithmeticError('registered growth bridge')
        trace.append((commit,journal,rebalance_status,marks,active_target,active_registered))
        return result
    with localcontext(DECIMAL_CONTEXT):
        rows=project_lifecycle(p,r.strategy,r.context,path,pp,end_age=r.horizon_age,_synthetic_settle=annual)
        if len(rows)!=q.retirement.years or not all(row.working for row in rows) or rows[-1].year!=q.retirement.last_year:raise ArithmeticError('chronology')
        if any(row.annual.reconciliation_error or row.annual.cash_reconciliation_error for row in rows):raise ArithmeticError('household reconciliation')
        last=rows[-1].annual;locked=sum((g.principal for g in gics),Z)
        # Same-year hypothetical valuation, not a real trade. Do not claim loss
        # benefits on a pool newly bought/reinvested in the final settlement.
        disallowed=sum((max(Z,v.acb-v.value) for k,v in portfolio.items() if trace[-1][0].steps[k].purchase or trace[-1][0].steps[k].reinvested),Z)
        effective=replace(last.closing.taxable,acb=last.closing.taxable.acb-disallowed)
        proxy=replace(last,closing=replace(last.closing,taxable=effective))
        terminal,deferred_terminal=terminal_value(proxy,pp,loss_sale_confirmed=True);metrics=lifetime_metrics(r,rows,terminal)
        if metrics.amt_flags:raise TerminalUnsupported('unmodeled AMT')
        annual_report=[]
        for row,(c,j,status,marks,active_target,active_registered) in zip(rows,trace):
            a=row.annual;value=sum((v.value for v in c.holdings.values()),Z)
            actual_equity=sum((v.value for k,v in c.holdings.items() if REGISTRY[k].equity_like),Z)
            actual_concentration=max((v.value/value for k,v in c.holdings.items() if REGISTRY[k].equity_like),default=Z) if value else Z
            annual_report.append(dict(year=row.year,cash=a.closing.cash,property_earmarked_cash=j['property_closing'],property_funding_gap=max(Z,q.preferences.property_opportunity.minimum_opening_cash-j['property_closing']) if q.preferences.property_opportunity else None,cash_excluding_property=a.closing.cash-j['property_closing'],capital=j,registered={k:getattr(a.closing.registered,k) for k in REGISTERED},registered_transactions=asdict(a.transactions),taxable_target=active_target,registered_targets=active_registered,registered_asset_accounting={k:dict(invested_opening=marks[k][0],post_return=marks[k][1],closing_balance=getattr(a.closing.registered,k),closing_policy_allocation=split(getattr(a.closing.registered,k),active_registered[k])) for k in REGISTERED},taxable={k:asdict(v) for k,v in c.holdings.items()},taxable_total=asdict(a.closing.taxable),taxable_income=asdict(c.aggregate.income),investment_cash_flow=c.aggregate.cash_flow,investment_steps={k:asdict(v) for k,v in c.steps.items()},gic_contracts=[asdict(g) for g in c.gics],gic_locked=sum((g.principal for g in c.gics),Z),gic_interest=c.gic_interest,gic_maturity=c.gic_maturity,rebalance_status=status,rebalance_sale=c.rebalance_sale,rebalance_purchase=c.rebalance_purchase,actual_liquid_equity_weight=actual_equity/value if value else Z,actual_liquid_max_single_equity_weight=actual_concentration,actual_liquid_weight_limit_exceeded=bool(value and (actual_equity/value>cap['maximum_equity_like_weight'] or actual_concentration>cap['maximum_single_equity_like_weight'])),income_tax=a.tax.total_income_tax,required_debt_shortfall=a.debt_payment_shortfall,debt_balances={d.id:d.balance for d in a.closing.debts},unmet_expenses=a.unmet_expenses,reserve_shortfall=a.reserve_shortfall,cash_error=a.cash_reconciliation_error,wealth_error=a.reconciliation_error,fully_funded=a.fully_funded))
        wealth=path.real_closing(terminal.after_tax_net_worth,rows[-1].year);feasible=all(row.annual.fully_funded and not row.annual.reserve_shortfall for row in rows)
        targets={'taxable':target,**registered_targets}
        if taxable_schedule or registered_schedule:
            # Report every distinct target bank in use, not only the default.
            for y in sorted(set(taxable_schedule)|set(registered_schedule)):
                targets[f'taxable_{y}']=taxable_schedule.get(y,target)
                targets.update({f'{k}_{y}':v for k,v in registered_schedule.get(y,registered_targets).items()})
        # Actual final liquid weights are measured in addition to intended weights.
        # Locked GIC principal and household reserves are NOT silently included in a
        # market-volatility statistic intended for liquid securities.
        liquid_value=sum((v.value for v in portfolio.values()),Z)
        if liquid_value:targets['actual_taxable_at_retirement']={k:v.value/liquid_value for k,v in portfolio.items()}
        risk=risk_report(cal,targets)
        historical=json.loads((ROOT/'phase4b_evidence/boc_rate_audit.json').read_text())
        gic_risk=dict(scope='fixed_contract_principal_at_par_no_default_simulation',risk_factors=REGISTRY['INV02'].risk_factors,locked_principal=locked,maturities=[dict(year=g.maturity_year,principal=g.principal,contract_rate=g.annual_rate) for g in gics],historical_posted_rates={str(t):historical[i] for t,i in ((1,'V80691339'),(3,'V80691340'),(5,'V80691341'))})
        return dict(scope='release_a_deterministic_synthetic_household_not_optimized',status='feasible' if feasible else 'financially_infeasible',years=len(rows),retirement_age=q.retirement.retirement_age,after_tax_wealth_real=wealth,market_net_worth_nominal=last.closing.comprehensive_net_worth,income_tax_pv=metrics.income_tax_pv,terminal_incremental_income_tax=terminal.incremental_income_tax,terminal_loss_benefit_excluded=disallowed,terminal_prior_loss_claim_deferred=deferred_terminal,closing_capital_loss_carryforward=last.closing.capital_loss_balance,locked_gic_at_retirement=locked,property_earmarked_cash=earmark,gross_liquid_financial_assets=last.closing.cash+last.closing.registered.tfsa+last.closing.taxable.value-locked,opening_allocation=opening_journal,registered_targets=registered_targets,taxable_target=target,target_risk=risk,gic_risk=gic_risk,other_risk_factors={k:REGISTRY[k].risk_factors for k in ('INV02','INV13','INV14')},gic_terms=plan.gic_terms.model_dump() if plan.gic_terms else None,gic_terms_by_year={y:t.model_dump() for y,t in plan.gic_terms_by_year.items()},plan_digest=_hash(plan.model_dump(mode='json')),economic_path_digest=path.digest,economic_contract_digest=_hash(dict(path=path.digest,calibration=cal.digest,extra_returns=extra_returns,default_gic_terms=plan.gic_terms.model_dump(mode='json') if plan.gic_terms else None,gic_terms_by_year={str(y):t.model_dump(mode='json') for y,t in plan.gic_terms_by_year.items()})),calibration_inputs=cal.model_dump(mode='json'),annual=annual_report,risk_constraint_scope='target_limits_enforced_actual_liquid_drift_reported_not_household_risk',actual_liquid_risk_limit_breach=any(a['actual_liquid_weight_limit_exceeded'] for a in annual_report),financial_feasibility_scope='deterministic_funding_and_reserves_only_not_stochastic_acceptance',expanded_asset_status='conditional_research_only' if plan.extra_assets else 'baseline_only')
