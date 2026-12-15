"""Presentation only: derive labels from pre-holdout evidence and actions from the ledger.
Never modify a policy or pick a new candidate using independent outcomes.
"""
from decimal import Decimal as D, ROUND_HALF_UP
from copy import deepcopy
Z=D(0)
OBJECTIVES=('mean_wealth','mean_tax_pv','lower_tail_wealth')
LABELS=('Growth-oriented','Tax-efficient','Downside protection')
USES={'rrsp':'RRSP contribution','tfsa':'TFSA contribution','fhsa':'FHSA contribution','taxable':'Taxable investment purchase','gic':'Taxable GIC purchase','debt':'Extra debt repayment','property':'Property savings deposit','cash':'Retained unallocated capital'}
ACTUAL={'taxable':'liquid_purchase','gic':'gic_purchase','debt':'extra_debt_paid','property':'property_deposit','cash':'retained_unallocated'}

def d(v):return D(str(v))
def money(v):return None if v is None else str(d(v).quantize(D('.01'),rounding=ROUND_HALF_UP))
def pct(v):return 'Unavailable' if v is None else f'{d(v)*100:.2f}%'
def cad(v):return 'Unavailable' if v is None else f'CAD {d(v):,.2f}'
def labels(policies):
    out=[['Baseline']]+[[] for _ in policies[1:]]
    pool=[(i,p) for i,p in enumerate(policies) if i and p.get('refined',{}).get('search_feasible') is True and all(p['refined'].get(k) is not None for k in OBJECTIVES)]
    if pool:
        vals={i:(-d(p['refined'][OBJECTIVES[0]]),d(p['refined'][OBJECTIVES[1]]),-d(p['refined'][OBJECTIVES[2]])) for i,p in pool}
        for j,label in enumerate(LABELS):
            best=min(v[j] for v in vals.values())
            for i,v in vals.items():
                if v[j]==best:out[i].append(label)
        if len(pool)>=2:
            lo=[min(v[j] for v in vals.values()) for j in range(3)];hi=[max(v[j] for v in vals.values()) for j in range(3)]
            score=lambda i:sum(((x-l)/(h-l))**2 if h>l else Z for x,l,h in zip(vals[i],lo,hi))
            # A compromise label is meaningful only when objectives actually differ.
            if any(h>l for l,h in zip(lo,hi)):
                best=min(score(i) for i in vals)
                for i in vals:
                    if score(i)==best:out[i].append('Balanced compromise')
    for i in range(1,len(out)):
        if not out[i]:out[i]=['Least-violation diagnostic' if policies[i].get('role')=='least_violation_diagnostic' else 'Distinct alternative']
    return out

def action_plan(p,base,profile=None):
    policy=p['policy'];plan=policy['plan'];h=p.get('holdout',{});bh=base.get('holdout',{});risk=p.get('risk_dimensions',p.get('risk',{}));rows=p.get('example_path');profile=profile or {};pref=profile.get('preferences',{});client=profile.get('profile',{})
    def delta(k):return money(d(bh[k])-d(h[k])) if bh.get(k) is not None and h.get(k) is not None else None
    annual=[];tax=[];debt=[];property_events=[];credit_events=[]
    for y in rows or []:
        c=y['capital'];f=y['financing'];tx=y['registered_transactions'];yr=y['year'];reg=c['registered_contributions']
        used={**{k:reg[k] for k in ('rrsp','tfsa','fhsa')},**{k:c[v] for k,v in ACTUAL.items()}}
        annual.append({'year':yr,'uses':{k:{'annual':money(v),'monthly_equivalent':money(d(v)/12)} for k,v in used.items()},'registered_transactions':tx,'registered_gic':c.get('registered_gic'),'precontribution_budget':money(c.get('registered_precontribution_budget')),'residual_budget':money(c.get('residual_budget')),'reserve_shortfall':money(y['reserve_shortfall']),'unmet_expenses':money(y['unmet_expenses']),'required_debt_shortfall':money(y['required_debt_shortfall'])})
        tax.append({'year':yr,'income_tax':money(y['income_tax']),'rrsp_deduction':money(tx.get('rrsp_deduction')),'fhsa_deduction':money(tx.get('fhsa_deduction'))})
        debt.append({'year':yr,'extra_paid':money(c['extra_debt_paid']),'required_shortfall':money(y['required_debt_shortfall']),'balances':y.get('debt_balances'),'records':c.get('debt_records')})
        if plan['financing'].get('rental'):property_events.append({'year':yr,**{k:f.get(k) for k in ('property_status','property_purchase','rental_gross','rental_current_cost','rental_mortgage_payment','rental_cash_flow_before_personal_tax','rental_mortgage_balance','rental_value')}})
        if plan['financing'].get('credit'):credit_events.append({'year':yr,**{k:f.get(k) for k in ('credit_status','credit_draw','credit_rate','credit_interest_incurred','credit_interest_claimed','credit_principal_paid','credit_closing','credit_combined_ltv')}})
    b_rows=base.get('example_path') or [];base_tax={y['year']:y['income_tax'] for y in b_rows}
    for t in tax:
        t['baseline_income_tax']=money(base_tax.get(t['year']));t['tax_saving']=money(d(base_tax[t['year']])-d(t['income_tax'])) if t['year'] in base_tax else None
    gate=bool(p.get('holdout_threshold_met',p.get('gate',False)))
    notes=['Fictional model-conditional policy, not personalized advice.','Preserve required payments, expenses and emergency reserve before discretionary investing. Contribution shares apply to the precontribution budget; remaining uses share a separate residual budget. Actual allocations obey room, liquidity and contract limits.','Dollar instructions are realized in one common independent scenario (nominal dollars). Monthly equivalents are annual amounts divided by 12, not payment schedules; rounding may cause cent differences. No annual amounts are invented when the path is unavailable.','RRSP and eligible FHSA cash deductions may lower incurred taxes; RRSP/RRIF withdrawals are taxable. TFSA contributions are not deductions; eligible growth and withdrawals are generally tax-free. FHSA qualifying home purchase withdrawals are not simulated; rental purchase is not a qualifying withdrawal.','Taxes are discounted incurred pre-retirement taxes; hypothetical retirement liquidation taxes are separate. Foreign withholding and registered security-level turnover are restricted.','Extra debt repayment targets higher-rate eligible debts first, respecting mortgage privileges. No discretionary allocation from forced withdrawals.','Reassess actual contribution room, cash availability, debt terms and allocations each year; apply year-specific policy overrides.']
    if not gate:notes.insert(1,'Required confidence gate not established: retain as exploratory evidence only, not a validated recommendation.')
    if plan['financing'].get('rental'):notes.append('Rental acquisition is conditional on eligible cash, reserve and stressed affordability; no direct borrowed down payment, no lender approval implied.')
    if plan['financing'].get('credit'):notes.append('Secured draw is conditional and limited to dedicated income-producing taxable investments; no registered use. Leverage magnifies losses, interest and collateral risk. Interest deductibility is conditional on tracing and supported payment rules.')
    risk_notes=[]
    if risk.get('status')=='descriptive_model_conditional':
        for section,k,label in [('downside','target_shortfall_probability','Retirement target missed'),('liquidity','reserve_breach_rate','Reserve breached'),('liquidity','unmet_expense_rate','Expenses unmet'),('financing','debt_shortfall_rate','Required debt payment shortfall'),('concentration','maximum_observed_property_share','Maximum observed property share'),('financing','maximum_observed_combined_ltv','Maximum observed combined LTV')]:
            risk_notes.append(f'{label}: {pct(risk[section].get(k))}.')
        risk_notes.append('Market volatility measures portfolio fluctuations, not household funding success. Worst-5% wealth summarizes severe modeled outcomes; sampling uncertainty does not quantify model error.')
        risk_notes.append(f"Effective worst-5% sample: {risk.get('tail_effective_count','Unavailable')} observations. "+('Preliminary downside estimate.' if risk.get('small_sample_downside') else 'Larger tail sample, not a guarantee.'))
        risk_notes.append(f"Negative terminal wealth: {pct(risk['downside'].get('negative_terminal_wealth_probability'))}. Maximum observed financial equity exposure: {pct(risk['concentration'].get('maximum_observed_financial_equity'))}.")
        for account,m in risk.get('market',{}).get('portfolio_risk',{}).items():
            risk_notes.append(f"{account.upper()} first-year liquid target volatility: {pct(m.get('volatility'))}; gross nominal, not the risk of actual future holdings.")
        if plan['financing'].get('rental'):risk_notes.append('Rental exposure introduces illiquidity, concentrated property value, vacancy, maintenance and mortgage renewal risk. Acquisition frequency is not the probability of a profitable investment.')
        if plan['financing'].get('credit'):risk_notes.append('Secured credit creates debt even when investments lose value; repayment, rate increases and collateral restrictions can reduce available liquidity.')
        if any(d(v)>0 for k,v in plan['annual'].items() if k=='gic') or plan.get('registered_gics',{}).get('purchase_shares'):risk_notes.append('GICs can lock capital and expose the household to inflation and reinvestment risk; do not count locked principal as immediately available cash.')
    else:risk_notes.append('Risk dimensions unavailable or incomplete; no favorable risk inference.')
    return {'labels':p.get('objective_labels',[]),'gate_met':gate,'independent_metrics':{k:h.get(k) for k in ('mean_wealth','mean_tax_pv','lower_tail_wealth','financial_success_rate','policy_success_rate','minimum_success','expected_paths','unsupported_paths')},'simultaneous_exact_lower_95':p.get('simultaneous_exact_lower_95'),'notes':notes,'risk_notes':risk_notes,'annual_shares':plan['annual'],'opening_shares':plan['opening'],'opening_example':p.get('example_opening_allocation'),'year_overrides':plan.get('by_year',{}),'account_targets':{'taxable':policy['target'],**policy['registered']},'taxable_targets_by_year':plan.get('taxable_targets_by_year',{}),'registered_targets_by_year':plan.get('registered_targets_by_year',{}),'registered_gic_policy':{k:v for k,v in plan.items() if 'registered_gic' in k},'gic_terms':plan.get('gic_terms'),'gic_terms_by_year':plan.get('gic_terms_by_year',{}),'rebalance':plan.get('rebalance'),'annual':annual,'example_unavailable':None if annual else p.get('example_path_unavailable','No verified annual trajectory.'),'tax_comparison':{'baseline_tax_pv':money(bh.get('mean_tax_pv')),'policy_tax_pv':money(h.get('mean_tax_pv')),'tax_saving_pv':delta('mean_tax_pv'),'annual_example':tax,'terminal_tax_example':money(p.get('example_terminal_tax')),'baseline_terminal_tax_example':money(base.get('example_terminal_tax'))},'debt':debt,'opening_debts':client.get('debts',[]),'opening_home':client.get('residence'),'paired_wealth_delta':money(d(h['mean_wealth'])-d(bh['mean_wealth'])) if h.get('mean_wealth') is not None and bh.get('mean_wealth') is not None else None,'rental':{'policy':plan['financing'].get('rental'),'terms':pref.get('property_opportunity'),'observed_frequency':h.get('property_acquisition_rate'),'annual':property_events},'credit':{'policy':plan['financing'].get('credit'),'terms':pref.get('secured_credit'),'observed_frequency':h.get('credit_draw_rate'),'annual':credit_events}}

def enrich(policies,profile=None):
    tags=labels(policies)
    for p,t in zip(policies,tags):p['objective_labels']=t
    for p in policies:p['action_plan']=action_plan(p,policies[0],profile)
    return policies

def markdown(p):
    a=p['action_plan'];out=['','### '+ ' / '.join(p['objective_labels']),*['- '+x for x in a['notes']], '', 'Labels compare only retained search-feasible alternatives on refinement paths; no holdout reselection or global optimality claim.', '', '| Use | Policy share | First-year realized | Monthly equivalent |','|---|---:|---:|---:|']
    first=a['annual'][0]['uses'] if a['annual'] else {}
    for k,v in a['annual_shares'].items():out.append(f'| {USES.get(k,k)} | {pct(v)} | {cad(first.get(k,{}).get("annual"))} | {cad(first.get(k,{}).get("monthly_equivalent"))} |')
    out+=['','Opening capital shares: '+', '.join(f'{k} {pct(v)}' for k,v in a['opening_shares'].items()),'','Account targets:']
    for account,weights in a['account_targets'].items():out.append('- '+account.upper()+': '+', '.join(f'{k} {pct(v)}' for k,v in weights.items()))
    t=a['tax_comparison'];out+=['',f'Baseline incurred tax PV: {cad(t["baseline_tax_pv"])}; policy: {cad(t["policy_tax_pv"])}; savings (negative means additional tax): {cad(t["tax_saving_pv"])}.',f'Illustrative hypothetical terminal incremental tax: {cad(t["terminal_tax_example"])}.','',*['- '+x for x in a['risk_notes']]]
    for k in ('rental','credit'):
        f=a[k]
        if f['policy']:out+=['',f'{k.title()} conditional policy: '+str(f['policy']),f'Observed execution: {pct(f["observed_frequency"])}.']
    if a['annual']:
        out+=['','| Year | RRSP | TFSA | FHSA | Taxable | GIC | Extra debt | Property savings | Retained |','|---|---:|---:|---:|---:|---:|---:|---:|---:|']
        for y in a['annual']:out.append('| '+' | '.join([str(y['year'])]+[cad(y['uses'][k]['annual']) for k in USES])+' |')
    else:out+=['','Annual instructions unavailable: '+str(a['example_unavailable'])]
    out+=['','Year-specific target overrides, debt records, actual registered transactions, tax comparisons and financing cash flows: see the accompanying full JSON.']
    return '\n'.join(out)+'\n'
