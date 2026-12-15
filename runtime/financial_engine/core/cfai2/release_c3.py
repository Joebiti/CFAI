"""Release B integrates opening financing/property transactions with Release A's
investment adapters. The frozen Release A evaluator remains reproducible.
"""
from .release_a import *
from .release_a import _preflight, _hash
from .annual_c1 import _annual_step
from .terminal_b1 import terminal_value
from .financing_b import ReleaseBPlan, PROPERTY_DEBT
from .ledger_b import FinancingLedger as PriorFinancingLedger
from .ledger_c2 import FinancingLedger
from .markets_c1 import stress_market,LiquidAdapter,HouseholdAdapter
from .registered_gic_b1 import ReadinessPlan, RegisteredBook
from cfai.economics import constant_path
from cfai.projection import ProjectionRequest
from .lifecycle_b1 import project_lifecycle
from .calibration_b1 import calibration

def evaluate(q:InvestmentRequest,opening:dict,target:dict,registered_targets:dict,plan:ReadinessPlan,*,policy=SYNTHETIC_POLICY,extra_returns=None, income_factors=None, primary_renewal_rates=None, include_risk=True, cost_bps=0, compact=False, extended_costs=True, terminal_costs=True):
    if type(cost_bps) is not int or not 0<=cost_bps<=100:raise ValueError("cost bps must be integer 0–100")
    if policy!=SYNTHETIC_POLICY or not q.preferences.confirmed or q.preferences.investment_style=='active':raise ValueError('confirmed fictional passive/no-preference policy required')
    plan=ReadinessPlan.from_json(plan.canonical_json())
    r=q.retirement.adapt();p=r.client_profile;path=r.economic_path;pp=ParameterProvider(r.financial_parameters)
    # Original preflight checks an unused two-pool return adapter. Validate its
    # static contract on the baseline; actual B.1 returns are checked separately
    # by EconomicPath and the stress settlement, not clipped or redrawn.
    _preflight(r.model_copy(update={'economic_path':constant_path(path.assumptions,q.retirement.last_year)}),pp)
    if income_factors is not None:
        if set(income_factors)!=set(range(2026,q.retirement.last_year+1)) or any(not isinstance(v,D) or not v.is_finite() or not Z<=v<=ONE for v in income_factors.values()):raise ValueError('explicit annual income fractions required')
    if primary_renewal_rates is not None and (set(primary_renewal_rates)!=set(range(2026,q.retirement.last_year+1)) or any(not isinstance(v,D) or not v.is_finite() or not Z<=v<=ONE for v in primary_renewal_rates.values())):raise ValueError('explicit annual primary mortgage renewal quotes required')
    regbook=RegisteredBook(q,plan);noncapital=()

    if income_factors is not None and (r.context.cpp_earnings_policy is not None or r.context.prb_policy is not None or r.context.annual_pension_adjustment_at_base):raise NotImplementedError('income shock requires no independent CPP projection/PRB or pension adjustment')
    fin=FinancingLedger(q,plan,pp,path,cost_bps=cost_bps) if extended_costs else PriorFinancingLedger(q,plan,pp,path);cal=calibration(q,plan);ids=cal.ids;eligible=eligibility(q,ids)['opportunities'];cap=capacity(q);allowed=[k for k in ids if eligible[k]['status']=='explore']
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
        nonlocal portfolio,gics,earmark,opening_journal,noncapital
        y=state.registered.year;econ=path.assumptions
        if primary_renewal_rates is not None and p.residence and p.residence.mortgage:
            state=replace(state,debts=tuple(replace(d,mortgage=replace(d.mortgage,renewal_rate=primary_renewal_rates[y])) if d.id==p.residence.mortgage.id and d.mortgage else d for d in state.debts))
        active_target=taxable_schedule.get(y,target);active_registered=registered_schedule.get(y,registered_targets)
        reserve=max(x.cash_reserve,cents(path.nominal(cents(cap['required_opening_reserve']),y)))
        opening_fee=Z
        if y==2026:
            original=state.comprehensive_net_worth;budget=max(Z,state.cash-reserve);alloc=split(budget,plan.opening.model_dump());earmark=alloc['property']
            if alloc['taxable']:
                # Start of first working year (before annual returns), exact purchase; no sale.
                buys=split(alloc['taxable'],active_target)
                fees={k:cents(v*D(cost_bps)/10000) if extended_costs else Z for k,v in buys.items()};opening_fee=sum(fees.values(),Z)
                portfolio={k:Position(v.value+buys.get(k,Z)-fees.get(k,Z),v.acb+buys.get(k,Z)) for k,v in portfolio.items()}
            if alloc['gic']:
                terms=plan.gic_terms_by_year.get(y,plan.gic_terms)
                gics+=(GIC(alloc['gic'],terms.annual_rate,y-1,terms.term_years),)
            state=replace(state,cash=state.cash-alloc['taxable']-alloc['gic'],taxable=Position(state.taxable.value+alloc['taxable']+alloc['gic']-opening_fee,state.taxable.acb+alloc['taxable']+alloc['gic']))
            if state.comprehensive_net_worth!=original-opening_fee:raise ArithmeticError('opening wealth changed')
            opening_journal=dict(existing_locked_principal=existing_principal,available_opening_cash=budget,allocations=alloc,wealth_error=state.comprehensive_net_worth-original+opening_fee,opening_purchase_fees=opening_fee)
        state,x,portfolio,earmark,reserve,fj,gross,cost,ri,hi=fin.prepare(state,x,portfolio,earmark,reserve,active_target,cal,y)
        shares=plan.by_year.get(y,plan.annual)
        fj['property_share_redirected_to_cash']=shares.property if fin.property else Z
        if fin.property and shares.property:shares=shares.model_copy(update={'cash':shares.cash+shares.property,'property':Z})
        annual_policy=replace(old_policy,rrsp_share=shares.rrsp,tfsa_share=shares.tfsa,fhsa_share=shares.fhsa,taxable_surplus_share=Z,debt_surplus_share=Z)
        rates={k:getattr(path.at(y).returns,REGISTRY[k].factor) for k in BASE_ASSETS}
        rates.update({k:(extra_returns[y][k] if extra_returns is not None else a.geometric_return) for k,a in plan.extra_assets.items()})
        returns={k:max(-ONE,v-econ.registered_fee) for k,v in rates.items()}
        grow=regbook.prepare(state.registered,active_registered,returns);marks=regbook.marks
        x=replace(x,registered_return=Z,other_cash_income=x.other_cash_income+cents(state.cash*econ.cash_yield)+gross,cash_reserve=reserve,economic_digest=path.digest)
        markets={};reinvest={};stress_adjustments={}
        for k in ids:
            if k in BASE_ASSETS:
                f=REGISTRY[k].factor;yield_=econ.cash_yield if f=='short_term' else getattr(econ.yields,f)
                name='interest' if k in ('INV01','INV15') else 'eligible_dividends' if k=='INV05' else 'foreign_income'
                dist=Distributions(**{name:cents(portfolio[k].value*yield_)});rr=Z
            else:dist,rr=plan.extra_assets[k].distributions.amounts(portfolio[k].value)
            markets[k],reinvest[k],stress_adjustments[k]=stress_market(portfolio[k],rates[k],econ.taxable_fee,dist,rr)
        liq=LiquidAdapter(portfolio,markets,active_target,reinvest,policy=policy)
        if x.next_limits!=pp.limits(y+1) or x.foreign_withholding_rate is not None:raise ValueError('unsupported annual withholding/parameter assumptions')
        def solve(adapter):return _annual_step(state,x,annual_policy,_taxable_adapter=adapter,account_growth=grow,allocation=shares.residual,earmarked=earmark,rental_gross=gross,rental_current_cost=cost,rental_interest=ri,heloc_interest=hi,rental_arrears_opening=fin.rental_arrears,registered_liquid_caps=regbook.liquid_caps,mandatory_paid=regbook.paid,noncapital_opening=noncapital)
        terms=plan.gic_terms_by_year.get(y,plan.gic_terms)
        adapter=HouseholdAdapter(liq,gics,y,terms,cost_bps=cost_bps);rebalance_status='not_requested'
        with pp.activate(y) as snapshot:
            if D(load_parameters('investment',y)['capital_gain_inclusion'])!=D('.5'):raise NotImplementedError('constant inclusion required')
            result,journal=solve(adapter)
            if plan.rebalance:
                rebalance_status='deferred_financial_need'
                if not any(journal['voluntary_withdrawals'].values()) and result.fully_funded and not result.reserve_shortfall:
                    candidate=HouseholdAdapter(liq,gics,y,terms,rebalance=True,cost_bps=cost_bps)
                    try:
                        trial,j=solve(candidate)
                        if not any(j['voluntary_withdrawals'].values()) and trial.fully_funded and not trial.reserve_shortfall:
                            adapter,result,journal=candidate,trial,j;rebalance_status='executed'
                    except UnsupportedLossSale:
                        rebalance_status='deferred_same_day_loss_or_reinvestment'
            # Tax claims depend on the actual sale/default events, not the reference
            # schedule. Recalculate with a monotonically reduced claim until stable.
            trace_lost=False
            for _ in range(3):
                provisional=adapter.settle(sale=result.gross_taxable_sale,purchase=journal['liquid_purchase'],gic_purchase=journal['gic_purchase'])
                r2,h2,lost=fin.check_claims(fj,provisional,liq,result,journal,ri,hi);trace_lost=lost
                if (r2,h2)==(ri,hi):break
                ri,hi=r2,h2
                # If a voluntary rebalance triggered loss of tracing, preserve the
                # conservative no-claim decision even when the trade is deferred.
                try:result,journal=solve(adapter)
                except UnsupportedLossSale:
                    if not adapter.rebalance:raise
                    adapter=HouseholdAdapter(liq,gics,y,terms,cost_bps=cost_bps);result,journal=solve(adapter);rebalance_status='deferred_financing_tax_or_loss'
                if adapter.rebalance and (any(journal['voluntary_withdrawals'].values()) or not result.fully_funded or result.reserve_shortfall):
                    adapter=HouseholdAdapter(liq,gics,y,terms,cost_bps=cost_bps);result,journal=solve(adapter);rebalance_status='deferred_financing_tax_or_distress'
            else:raise ArithmeticError('financing tax claim solver did not stabilize')
            result=replace(result,parameter_digest=snapshot.digest,parameter_status=snapshot.status,economic_digest=path.digest,gains_method=x.gains_method)
        commit=adapter.settle(sale=result.gross_taxable_sale,purchase=journal['liquid_purchase'],gic_purchase=journal['gic_purchase'])
        if commit.aggregate!=result.investment_result or commit.aggregate.closing!=result.closing.taxable:raise ArithmeticError('annual commit mismatch')
        portfolio=commit.holdings;gics=commit.gics;earmark=journal['property_closing']
        if sum((sum(m[1].values(),Z)-sum(m[0].values(),Z) for m in marks.values()),Z)!=result.registered_result.investment_growth:raise ArithmeticError('registered growth bridge')
        fin.finish(state,result,fj,journal,liq,commit,ri,hi,trace_lost,y)
        if regbook.due!=regbook.paid:fin.prev_funded=False
        noncapital=journal['noncapital_closing']
        rg=regbook.finish(result,y,result.fully_funded and not result.reserve_shortfall and not any(journal['voluntary_withdrawals'].values()) and regbook.due==regbook.paid)
        journal.update(taxable_transaction_costs=dict(purchase=sum((adapter.fee(v.purchase) for v in commit.steps.values()),Z)+opening_fee+fj.get('credit_purchase_fees',Z),sale=sum((v.sale_fee for v in commit.steps.values()),Z),bps=cost_bps),registered_gic=rg,stress_adjustments=stress_adjustments,tax_loss_benefit_excluded=commit.tax_loss_benefit_excluded,unrecognized_worthless_basis=commit.unrecognized_worthless_basis)
        trace.append((commit,journal,rebalance_status,marks,active_target,active_registered))
        return result
    with localcontext(DECIMAL_CONTEXT):
        rows=project_lifecycle(p,r.strategy,r.context,path,pp,end_age=r.horizon_age,_synthetic_settle=annual,_employment_override=(lambda y:cents(path.nominal(p.employment_income,y,'salary_growth')*income_factors[y])) if income_factors is not None else None,_business_override=(lambda y:cents(p.business_net_income*path.factor(y,'business_growth')*(income_factors[y] if p.business_net_income>0 else ONE))) if income_factors is not None else None)
        if len(rows)!=q.retirement.years or not all(row.working for row in rows) or rows[-1].year!=q.retirement.last_year:raise ArithmeticError('chronology')
        if any(row.annual.reconciliation_error or row.annual.cash_reconciliation_error for row in rows):raise ArithmeticError('household reconciliation')
        last=rows[-1].annual;locked=sum((g.principal for g in gics),Z)
        # Same-year hypothetical valuation, not a real trade. Do not claim loss
        # benefits on a pool newly bought/reinvested in the final settlement.
        terminal_fees={k:(cents(v.value*D(cost_bps)/10000) if terminal_costs and k!='INV01' else Z) for k,v in portfolio.items()}
        terminal_fee=sum(terminal_fees.values(),Z)
        disallowed=sum((max(Z,v.acb-v.value+terminal_fees[k]) for k,v in portfolio.items() if trace[-1][0].steps[k].purchase or trace[-1][0].steps[k].reinvested),Z)
        effective=replace(last.closing.taxable,value=last.closing.taxable.value-terminal_fee,acb=last.closing.taxable.acb-disallowed)
        proxy=replace(last,closing=replace(last.closing,taxable=effective))
        rental_value=fin.property.value if fin.property else Z
        rental_acb=fin.property.acb if fin.property else Z
        sale_cost=cents(rental_value*plan.financing.rental.sale_cost_rate) if fin.property else Z
        terminal,deferred_terminal=terminal_value(proxy,pp,loss_sale_confirmed=True,rental_value=rental_value,rental_acb=rental_acb,rental_sale_cost=sale_cost);metrics=lifetime_metrics(r,rows,terminal)
        if metrics.amt_flags:raise TerminalUnsupported('unmodeled AMT')
        annual_report=[]
        for row,(c,j,status,marks,active_target,active_registered),fj in zip(rows,trace,fin.trace):
            a=row.annual;value=sum((v.value for v in c.holdings.values()),Z)
            if compact:
                annual_report.append(dict(financing=fj,year=row.year,cash=a.closing.cash,property_earmarked_cash=j['property_closing'],capital={'registered_gic':j['registered_gic'],'taxable_transaction_costs':j['taxable_transaction_costs']},registered={k:getattr(a.closing.registered,k) for k in REGISTERED},registered_transactions=asdict(a.transactions),registered_asset_accounting={k:dict(invested_opening=marks[k][0],post_return=marks[k][1],closing_balance=getattr(a.closing.registered,k),closing_policy_allocation={**split(getattr(a.closing.registered,k)-j['registered_gic']['locked'][k],active_registered[k]),'INV02':j['registered_gic']['locked'][k]}) for k in REGISTERED},taxable={k:asdict(v) for k,v in c.holdings.items()},investment_steps={k:asdict(v) for k,v in c.steps.items()},gic_contracts=[asdict(g) for g in c.gics],gic_locked=sum((g.principal for g in c.gics),Z),income_tax=a.tax.total_income_tax,required_debt_shortfall=a.debt_payment_shortfall,debt_balances={d.id:d.balance for d in a.closing.debts},unmet_expenses=a.unmet_expenses,reserve_shortfall=a.reserve_shortfall))
            else:
                j={**j,'noncapital_opening':[asdict(v) for v in j['noncapital_opening']],'noncapital_closing':[asdict(v) for v in j['noncapital_closing']]}
                actual_equity=sum((v.value for k,v in c.holdings.items() if REGISTRY[k].equity_like),Z)
                actual_concentration=max((v.value/value for k,v in c.holdings.items() if REGISTRY[k].equity_like),default=Z) if value else Z
                annual_report.append(dict(financing=fj,year=row.year,market_net_worth_nominal=fj['closing_household_net_worth'],total_liabilities=fj['closing_total_liabilities'],cash=a.closing.cash,property_earmarked_cash=j['property_closing'],property_funding_gap=(Z if fj['property_status'] in ('acquired','held') else max(Z,q.preferences.property_opportunity.minimum_opening_cash-j['property_closing'])) if q.preferences.property_opportunity else None,cash_excluding_property=a.closing.cash-j['property_closing'],capital=j,registered={k:getattr(a.closing.registered,k) for k in REGISTERED},registered_transactions=asdict(a.transactions),taxable_target=active_target,registered_targets=active_registered,registered_asset_accounting={k:dict(invested_opening=marks[k][0],post_return=marks[k][1],closing_balance=getattr(a.closing.registered,k),closing_policy_allocation={**split(getattr(a.closing.registered,k)-j['registered_gic']['locked'][k],active_registered[k]),'INV02':j['registered_gic']['locked'][k]}) for k in REGISTERED},taxable={k:asdict(v) for k,v in c.holdings.items()},taxable_total=asdict(a.closing.taxable),taxable_income=asdict(c.aggregate.income),investment_cash_flow=c.aggregate.cash_flow,investment_steps={k:asdict(v) for k,v in c.steps.items()},gic_contracts=[asdict(g) for g in c.gics],gic_locked=sum((g.principal for g in c.gics),Z),gic_interest=c.gic_interest,gic_maturity=c.gic_maturity,rebalance_status=status,rebalance_sale=c.rebalance_sale,rebalance_purchase=c.rebalance_purchase,actual_liquid_equity_weight=actual_equity/value if value else Z,actual_liquid_max_single_equity_weight=actual_concentration,actual_liquid_weight_limit_exceeded=bool(value and (actual_equity/value>cap['maximum_equity_like_weight'] or actual_concentration>cap['maximum_single_equity_like_weight'])),income_tax=a.tax.total_income_tax,required_debt_shortfall=a.debt_payment_shortfall,debt_balances={d.id:d.balance for d in a.closing.debts},unmet_expenses=a.unmet_expenses,reserve_shortfall=a.reserve_shortfall,cash_error=a.cash_reconciliation_error,wealth_error=a.reconciliation_error,fully_funded=a.fully_funded))
        wealth=path.real_closing(terminal.after_tax_net_worth,rows[-1].year);feasible=all(row.annual.fully_funded and not row.annual.reserve_shortfall for row in rows) and not any(j.get('credit_collateral_breach') or j.get('draw_liquidation_conflict') for j in fin.trace) and not any(j['capital']['registered_gic']['rrif_minimum_shortfall'] for j in annual_report)
        if compact:
            return dict(terminal_taxable_disposition_fee=terminal_fee,status='feasible' if feasible else 'financially_infeasible',years=len(rows),after_tax_wealth_real=wealth,income_tax_pv=metrics.income_tax_pv,rental_property=asdict(fin.property) if fin.property else None,secured_credit_cumulative_draw=fin.cumulative,rrif_minimum_shortfall=sum((a['capital']['registered_gic']['rrif_minimum_shortfall'] for a in annual_report),Z),annual=annual_report)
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
        risk=risk_report(cal,targets) if include_risk else None
        historical=json.loads((ROOT/'phase4b_evidence/boc_rate_audit.json').read_text())
        gic_risk=dict(scope='fixed_contract_principal_at_par_no_default_simulation',risk_factors=REGISTRY['INV02'].risk_factors,locked_principal=locked,maturities=[dict(year=g.maturity_year,principal=g.principal,contract_rate=g.annual_rate) for g in gics],historical_posted_rates={str(t):historical[i] for t,i in ((1,'V80691339'),(3,'V80691340'),(5,'V80691341'))})
        return dict(terminal_taxable_disposition_fee=terminal_fee,scope='release_c3_restricted_taxable_cost',transaction_cost_bps=cost_bps,transaction_cost_scope='Annual, opening and credit-draw taxable orders; hypothetical terminal liquid securities sale fees when enabled; registered turnover and reinvestment excluded' if extended_costs else 'Annual taxable orders only; no registered, opening, credit draw or terminal costs',financing_policy=plan.financing.model_dump(mode='json'),rental_property=asdict(fin.property) if fin.property else None,rental_value_at_retirement=rental_value,rental_acb_at_retirement=rental_acb,rental_sale_cost_proxy=sale_cost,rental_capital_gain_proxy=max(Z,rental_value-sale_cost-rental_acb),rental_terminal_tax_valuation_scope='hypothetical capital-property disposition; no actual sale, CCA, flipping-rule or property loss credit',rental_loss_benefit_excluded=max(Z,rental_acb-rental_value+sale_cost),secured_credit_cumulative_draw=fin.cumulative,secured_credit_at_retirement=fin._balance(last.closing,fin.facility.facility_id) if fin.facility else Z,secured_credit_trace_valid=fin.trace_valid,rental_mortgage_at_retirement=fin._balance(last.closing,PROPERTY_DEBT),financing_risk=dict(scope='deterministic_contract_and_stress_indicators_not_probability',property_risks=('vacancy','maintenance','appreciation','illiquidity','renewal','concentration'),credit_risks=('interest_rate','collateral','leverage','financial_distress'),collateral_breach=any(j.get('credit_collateral_breach') for j in fin.trace),annual=fin.trace),status='feasible' if feasible else 'financially_infeasible',years=len(rows),retirement_age=q.retirement.retirement_age,after_tax_wealth_real=wealth,market_net_worth_nominal=last.closing.comprehensive_net_worth+rental_value,income_tax_pv=metrics.income_tax_pv,terminal_incremental_income_tax=terminal.incremental_income_tax,terminal_loss_benefit_excluded=disallowed,terminal_prior_loss_claim_deferred=deferred_terminal,terminal_unused_registered_deductions_excluded={'rrsp':last.closing.registered.rrsp_unused,'fhsa':last.closing.registered.fhsa_unused},closing_capital_loss_carryforward=last.closing.capital_loss_balance,locked_gic_at_retirement=locked,property_earmarked_cash=earmark,gross_liquid_financial_assets=last.closing.cash+last.closing.registered.tfsa-regbook.principal('tfsa')+last.closing.taxable.value-locked,registered_gic_locked_at_retirement={k:regbook.principal(k) for k in REGISTERED},closing_noncapital_loss_vintages=[asdict(v) for v in noncapital],rrif_minimum_shortfall=sum((a['capital']['registered_gic']['rrif_minimum_shortfall'] for a in annual_report),Z),income_factors=income_factors,primary_renewal_rates=primary_renewal_rates,opening_allocation=opening_journal,registered_targets=registered_targets,taxable_target=target,target_risk=risk,gic_risk=gic_risk,other_risk_factors={k:REGISTRY[k].risk_factors for k in ('INV02','INV13','INV14')},gic_terms=plan.gic_terms.model_dump() if plan.gic_terms else None,gic_terms_by_year={y:t.model_dump() for y,t in plan.gic_terms_by_year.items()},plan_digest=_hash(plan.model_dump(mode='json')),economic_path_digest=path.digest,economic_contract_digest=_hash(dict(path=path.digest,financing_conditions=plan.financing.model_dump(mode='json')['conditions'],calibration=cal.digest,extra_returns=extra_returns,income_factors=income_factors,primary_renewal_rates=primary_renewal_rates,default_gic_terms=plan.gic_terms.model_dump(mode='json') if plan.gic_terms else None,gic_terms_by_year={str(y):t.model_dump(mode='json') for y,t in plan.gic_terms_by_year.items()})),calibration_inputs=cal.model_dump(mode='json'),annual=annual_report,risk_constraint_scope='target_limits_enforced_actual_liquid_drift_reported_not_household_risk',actual_liquid_risk_limit_breach=any(a['actual_liquid_weight_limit_exceeded'] for a in annual_report),financial_feasibility_scope='deterministic_funding_reserves_collateral_and_draw_liquidation_only_not_stochastic_acceptance',expanded_asset_status='conditional_research_only' if plan.extra_assets else 'baseline_only')
