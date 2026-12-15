"""Distinct registered-account allocations, annual frictionless synthetic rebalancing.
Taxable accounting stays on Phase 4A cash-flow policy. No new asset activation.
"""
from .assets import *
from .assets import _preflight
from .annual4b import _annual_step
from cfai.ledger import grow_balance
from cfai.registered import rrif_factor

REGISTERED=('rrsp','tfsa','fhsa','rrif')

def account_marks(balance, weights, returns):
    opening=split(balance,weights)
    closing={k:grow_balance(v,returns[k]) for k,v in opening.items()}
    return opening,closing

def evaluate_household(q:InvestmentRequest,opening:dict,target:dict,registered_targets:dict,*,policy:str):
    """Separate account policies; frictionless annual registered rebalancing.
    Explicit fictional holdings; no real-client suitability assessment.
    """
    if policy!=SYNTHETIC_POLICY or not q.preferences.confirmed or q.preferences.investment_style=='active':raise ValueError('confirmed passive/no-preference fictional policy required')
    eligible=eligibility(q)['opportunities']; allowed=[k for k in BASE_ASSETS if eligible[k]['status']=='explore']; cap=capacity(q)
    def checked(w):
        w=weights_check(w,allowed)
        if sum((v for k,v in w.items() if REGISTRY[k].equity_like),Z)>cap['maximum_equity_like_weight'] or any(v>cap['maximum_single_equity_like_weight'] for k,v in w.items() if REGISTRY[k].equity_like):raise ValueError('portfolio violates profile limits')
        return w
    target=checked(target)
    if set(registered_targets)!=set(REGISTERED):raise ValueError('all four registered account policies required')
    registered_targets={k:checked(w) for k,w in registered_targets.items()}
    r=q.retirement.adapt();p=r.client_profile; s=r.strategy; a=p.accounts; pp=ParameterProvider(r.financial_parameters);_preflight(r,pp)
    if set(opening)-set(BASE_ASSETS) or any(type(v) is not Position for v in opening.values()):raise ValueError('unsupported opening pool')
    portfolio={k:opening.get(k,Position(Z,Z)) for k in BASE_ASSETS}
    if sum((v.value for v in portfolio.values()),Z)!=a.taxable or sum((v.acb for v in portfolio.values()),Z)!=a.taxable_acb:raise ValueError('opening holdings must reconcile to profile value and ACB')
    accounts=set(q.preferences.permitted_accounts)
    if any(getattr(s,k+'_share') and k not in accounts for k in ('rrsp','tfsa','fhsa')) or (s.taxable_surplus_share and 'taxable' not in accounts) or (s.fhsa_rrsp_transfer_target and 'fhsa' not in accounts):raise ValueError('strategy contributes to excluded account')
    if s.debt_surplus_share and 'INV14' not in q.preferences.permitted_opportunities:raise ValueError('debt repayment opportunity excluded')
    trace=[]; account_trace=[]; path=r.economic_path
    def annual(state,x,annual_policy,eq):
        nonlocal portfolio
        y=state.registered.year; econ=path.assumptions
        returns={k:getattr(path.at(y).returns,REGISTRY[k].factor)-econ.registered_fee for k in BASE_ASSETS}
        def grow(account,balance):
            return sum(account_marks(balance,registered_targets[account],returns)[1].values(),Z)
        reg=state.registered
        mandatory=Z if reg.rrif_open_year is None or reg.rrif_open_year==y else cents(reg.rrif*rrif_factor(reg.rrif_age_start))
        marks={k:account_marks(getattr(reg,k)-(mandatory if k=='rrif' else Z),registered_targets[k],returns) for k in REGISTERED}
        reserve=max(x.cash_reserve,cents(path.nominal(cents(cap['required_opening_reserve']),y)))
        x=replace(x,registered_return=Z,other_cash_income=x.other_cash_income+cents(state.cash*econ.cash_yield),cash_reserve=reserve,economic_digest=path.digest)
        if y==q.retirement.last_year:annual_policy=replace(annual_policy,taxable_surplus_share=Z)
        adapter=Adapter(portfolio,baseline_market(path,y,portfolio),target,policy=policy)
        if x.next_limits!=pp.limits(y+1) or x.foreign_withholding_rate is not None:raise ValueError('unsupported annual parameter or withholding assumptions')
        with pp.activate(y) as snapshot:
            if D(load_parameters('investment',y)['capital_gain_inclusion'])!=D('.5'):raise NotImplementedError('constant inclusion required')
            result=_annual_step(state,x,annual_policy,_taxable_adapter=adapter,account_growth=grow)
            result=replace(result,parameter_digest=snapshot.digest,parameter_status=snapshot.status,economic_digest=path.digest,gains_method=x.gains_method)
        committed=adapter.settle(sale=result.gross_taxable_sale,purchase=result.investment_result.purchase)
        if committed.aggregate!=result.investment_result or committed.aggregate.closing!=result.closing.taxable:raise ArithmeticError('annual commit mismatch')
        portfolio=committed.holdings;trace.append(committed)
        growth=sum((sum(m[1].values(),Z)-sum(m[0].values(),Z) for m in marks.values()),Z)
        if growth!=result.registered_result.investment_growth:raise ArithmeticError('registered growth bridge mismatch')
        account_trace.append({k:dict(invested_opening=marks[k][0],post_return=marks[k][1],growth=sum(marks[k][1].values(),Z)-sum(marks[k][0].values(),Z),closing_balance=getattr(result.closing.registered,k),next_target_allocation=split(getattr(result.closing.registered,k),registered_targets[k])) for k in REGISTERED})
        return result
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
        return dict(scope='phase4b_deterministic_synthetic_household_not_optimized',status='feasible' if all(row.annual.fully_funded and not row.annual.reserve_shortfall for row in rows) else 'financially_infeasible',years=len(rows),retirement_age=q.retirement.retirement_age,after_tax_wealth_real=wealth,market_net_worth_nominal=last.comprehensive_net_worth,income_tax_pv=metrics.income_tax_pv,terminal_incremental_income_tax=terminal.incremental_income_tax,registered_targets=registered_targets,taxable_target=target,target_risk=target_risk(q,{'taxable':target,**registered_targets}),risk_constraint_scope='target_weights_only_existing_taxable_holdings_may_drift',asset_risk_factors={k:REGISTRY[k].risk_factors for k in set(target)|{k for w in registered_targets.values() for k in w}|{k for k,v in opening.items() if v.value}},closing_holdings={k:asdict(v) for k,v in portfolio.items()},annual=[dict(year=row.year,registered_asset_accounting=account_trace[i],cash=row.annual.closing.cash,registered={k:getattr(row.annual.closing.registered,k) for k in ('rrsp','tfsa','fhsa','rrif')},taxable={k:asdict(v) for k,v in t.holdings.items()},taxable_income=asdict(t.aggregate.income),taxable_purchase=t.aggregate.purchase,taxable_sale=t.aggregate.sale,assessed_income_tax=row.annual.tax.total_income_tax,cash_error=row.annual.cash_reconciliation_error,wealth_error=row.annual.reconciliation_error) for i,(row,t) in enumerate(zip(rows,trace))])
