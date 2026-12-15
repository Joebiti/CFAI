"""Release B settlement: same tax/registered/debt kernels, shared residual budget.
Archived annual4b remains untouched. Changes are confined to capital allocation.
"""
from cfai.annual_state import *
from .registered_b1 import step
from .tax_b1 import annual_income_b1 as annual_income_b

def _annual_step(s: AnnualState, x: AnnualInputs, policy: AnnualPolicy, *, _taxable_adapter=None, _tax_assessor=None, account_growth=None, allocation, earmarked=Z, rental_gross=Z, rental_current_cost=Z, rental_interest=Z, heloc_interest=Z, rental_arrears_opening=Z, registered_liquid_caps=None, mandatory_paid=None, noncapital_opening=()):
    """Pure annual transition; no implicit borrowing. Explicit parameter scenario required beyond 2026.
    Reserve is a soft target; expenses take precedence if all assets exhausted.
    Tax-aware cent bisection finds a sufficient withdrawal, not guaranteed global
    cent-minimum due to tax rounding. One pool; unsupported loss sales fail loudly.
    """
    assessor=annual_income_b if _tax_assessor is None else _tax_assessor
    r=s.registered
    due=s.gis_correction_balance+x.gis_correction_recognized
    settled=x.gis_correction_settled
    if settled and (due*settled<=0 or abs(settled)>abs(due)): raise ValueError("GIS settlement exceeds or reverses recognized balance")
    if s.gis_correction_balance and x.gis_correction_recognized: raise ValueError("overlapping GIS corrections unsupported")
    if (x.gains_method=='published_2026' and r.year!=2026) or (x.gains_method=='projected_frozen_q4' and r.year<=2026):
        raise ValueError('GAINS provenance does not match settlement year')
    if x.retirement.age_at_year_end!=r.age_end: raise ValueError('retirement age mismatch')
    if x.cpp_projection is None:
        coverage=full_year_coverage(age_at_year_end=r.age_end,receiving_cpp=x.retirement.cpp>0,elected_stop_cpp=x.elected_stop_cpp,has_earnings=bool(x.employment_income or x.business_net_income>0))
    else:
        if x.elected_stop_cpp: raise ValueError('use either legacy election or explicit CPP projection, not both')
        validate_projection_age(x.cpp_projection,age_at_year_end=r.age_end,receiving_cpp=x.retirement.cpp>0,has_earnings=bool(x.employment_income or x.business_net_income>0))
        coverage=x.cpp_projection.coverage
    earned=x.rrsp_earned_income if x.rrsp_earned_income is not None else x.employment_income+x.business_net_income
    if x.rrsp_earned_income is None and (x.pension_adjustment or x.employment_pensionable_earnings is not None):
        raise ValueError('explicit RRSP earned income required for nonstandard employment/pension case')
    earned+=rental_gross-rental_current_cost-rental_interest
    mandatory=Z if r.rrif_open_year is None or r.rrif_open_year==r.year else cents(r.rrif*rrif_factor(r.rrif_age_start))
    if mandatory_paid is not None:mandatory=mandatory_paid
    grow=lambda k,v: grow_balance(v,x.registered_return) if account_growth is None else account_growth(k,v)
    caps={'rrsp':grow('rrsp',r.rrsp),'tfsa':grow('tfsa',r.tfsa),
          'rrif':grow('rrif',r.rrif-mandatory),'fhsa':grow('fhsa',r.fhsa),
          'taxable':grow_balance(s.taxable.value,x.taxable_price_return) if _taxable_adapter is None else _taxable_adapter.sale_capacity}
    if registered_liquid_caps is not None:
        for k,v in registered_liquid_caps.items():
            if not Z<=v<=caps[k]:raise ArithmeticError('registered liquid cap mismatch')
            caps[k]=v
    open_fhsa=bool(r.fhsa_open_year is None and x.fhsa_open_eligible and (policy.fhsa_share or policy.fhsa_rrsp_transfer_target))
    fhsa_room=FH if open_fhsa else r.fhsa_room
    due_schedule={d.id: mortgage_year(d.balance,d.annual_rate,d.mortgage).due if d.mortgage else min(d.balance+cents(d.balance*d.annual_rate),d.scheduled_payment) for d in s.debts}
    debt_due=total(due_schedule.values())
    external=x.employment_income+x.business_net_income+x.retirement.gross+x.other_cash_income+x.gains_income
    inflows=x.employment_income+max(Z,x.business_net_income)+x.retirement.gross+x.other_cash_income+x.gains_income
    if not Z<=rental_arrears_opening<=s.business_arrears:raise ValueError("rental arrears subset mismatch")
    ordinary_business_due=s.business_arrears-rental_arrears_opening+max(Z,-x.business_net_income)
    rental_operating_due=rental_arrears_opening+rental_current_cost
    business_due=ordinary_business_due+rental_operating_due
    non_tax_due=business_due+debt_due+x.essential_expenses+x.discretionary_expenses
    old_charges=s.tax_arrears+s.payroll_arrears
    evaluations=0
    def evaluate(w, tx_extra=None):
        nonlocal evaluations
        extra={'open_fhsa':open_fhsa,'fhsa_deduction':r.fhsa_unused,**(tx_extra or {})}
        tx=Transactions(rrsp_withdrawal=w['rrsp'],tfsa_withdrawal=w['tfsa'],rrif_extra_withdrawal=w['rrif'],fhsa_taxable_withdrawal=w['fhsa'],**extra)
        # Sufficient gross pre-tax budget, with exact post-tax settlement verified below.
        inv=(investment_step(s.taxable,price_return=x.taxable_price_return,distributions=x.distributions,sale=w['taxable'],loss_eligible=x.taxable_loss_eligible)
             if _taxable_adapter is None else _taxable_adapter.evaluate(sale=w['taxable']))
        available=s.cash+inflows+inv.cash_flow
        reg=step(r,tx,annual_return=x.registered_return,available_cash=available,earned_income=earned,pension_adjustment=x.pension_adjustment,next_limits=x.next_limits,fhsa_open_eligible=x.fhsa_open_eligible,account_growth=account_growth,mandatory_paid=mandatory_paid)
        retire=replace(x.retirement,rrif_withdrawals=reg.mandatory_rrif+tx.rrif_extra_withdrawal)
        kwargs=dict(noncapital_opening=noncapital_opening,rental_gross=rental_gross,rental_current_cost=rental_current_cost,rental_interest=rental_interest,heloc_interest=heloc_interest,employment_income=x.employment_income,business_net_income=x.business_net_income,other_ordinary_income=x.other_cash_income+reg.taxable_withdrawals-retire.rrif_withdrawals,cpp_coverage=coverage,self_employed_ei_opt_in=x.self_employed_ei_opt_in,other_net_income_deductions=reg.deductions,employment_pensionable_earnings=x.employment_pensionable_earnings,employment_insurable_earnings=x.employment_insurable_earnings,eligible_reduction_dependants=x.eligible_reduction_dependants,investment_income=inv.income,prior_capital_loss_balance=s.capital_loss_balance,retirement=retire,year=r.year,lift_context=x.lift_context,cwb_context=x.cwb_context,cpp_projection=x.cpp_projection,gains_income=x.gains_income,ordinary_amt=x.ordinary_amt,amt_history=s.amt_history,foreign_withholding_rate=x.foreign_withholding_rate)
        try:
            tax=assessor(**kwargs); evaluations+=1
        except NotImplementedError as exc:
            if (str(exc)!="high-income GIS repayment worksheet requires ordinary-case opt-in" or not x.ordinary_supplement_repayment or _tax_assessor is not None or s.gis_correction_balance or not retire.oas or not retire.gis or x.employment_income or x.business_net_income):
                raise
            # Retry only the specific ordinary worksheet guard, inside the same
            # annual cash solver. Persist the opt-in in the exact tax inputs.
            kwargs["ordinary_supplement_repayment"]=True
            tax=assessor(**kwargs); evaluations+=2
        # Preserve unused FHSA deductions rather than create an unmodeled noncapital
        # loss solely from the FHSA claim. This is not a tax-optimal deduction policy.
        if tx.fhsa_deduction and tax.net_income_before_floor<0:
            allowed=max(Z,tx.fhsa_deduction+tax.net_income_before_floor)
            tx=replace(tx,fhsa_deduction=allowed)
            reg=step(r,tx,annual_return=x.registered_return,available_cash=available,earned_income=earned,pension_adjustment=x.pension_adjustment,next_limits=x.next_limits,fhsa_open_eligible=x.fhsa_open_eligible,account_growth=account_growth,mandatory_paid=mandatory_paid)
            kwargs['other_net_income_deductions']=reg.deductions
            tax=assessor(**kwargs); evaluations+=1
        claim=min(s.capital_loss_balance,tax.investment.taxable_capital_gain,tax.taxable_income)
        deferred=Z
        if claim:
            try:
                tax=assessor(**kwargs,prior_capital_loss_claim=claim); evaluations+=1
            except NotImplementedError as exc:
                # Claim is elective. Preserve loss balance, not an invented AMT basis.
                if str(exc)!='AMT historical capital-loss basis required above exemption':raise
                deferred=claim;claim=Z;evaluations+=1
        funds=available+reg.cash_delta+tax.cwb_cash_total
        surplus=funds-tax.total_personal_charges-old_charges-non_tax_due
        return surplus, funds, reg, inv, tax, tx, tuple(sorted({**kwargs, "prior_capital_loss_claim":claim}.items())),deferred
    w=dict.fromkeys(caps,Z)
    # Target includes mandatory RRIF. Only lifecycle retirement years enable it.
    remaining=max(Z,policy.retirement_draw_target-mandatory)
    for name in ('rrsp','rrif'):
        w[name]=min(caps[name],remaining); remaining-=w[name]
    planned=w['rrsp']+w['rrif']
    result=evaluate(w)
    # Fill the reserve target using priority accounts; if unavailable, spend reserve.
    for name in ORDERS[policy.withdrawal_policy]:
        if result[0]>=x.cash_reserve: break
        cap=caps[name]
        if not cap: continue
        # Start from net shortage, expand only as needed. This avoids unnecessarily
        # evaluating full liquidation (which may hit an unsupported tax regime).
        lo=int(w[name]*100); max_cents=int(cap*100)
        if lo==max_cents: continue
        hi=min(max_cents,lo+max(1,int((x.cash_reserve-result[0])*100)))
        while True:
            w[name]=D(hi)/100
            upper=evaluate(w)
            if upper[0]>=x.cash_reserve or hi==max_cents: break
            lo=hi; hi=min(max_cents,hi*2)
        if upper[0]<x.cash_reserve:
            result=upper; continue
        while hi-lo>1:
            mid=(lo+hi)//2; w[name]=D(mid)/100
            trial=evaluate(w)
            if trial[0]>=x.cash_reserve: hi=mid
            else: lo=mid
        w[name]=D(hi)/100; result=evaluate(w)
        if result[0]<x.cash_reserve: raise ArithmeticError('withdrawal solver failed sufficient endpoint')
        break
    # Contributions from positive pre-contribution after-tax surplus above reserve.
    # Tax savings are not recycled into registered contributions within this year.
    contribution_budget=Z
    if not any(w.values()) and result[0]>x.cash_reserve:
        budget=max(Z,result[0]-x.cash_reserve-earmarked-result[4].cwb_cash_total)
        contribution_budget=budget
        def alloc(share,room): return min(room,(budget*share).quantize(D('.01'),rounding=ROUND_DOWN))
        rr=alloc(policy.rrsp_share,r.rrsp_room); tf=alloc(policy.tfsa_share,r.tfsa_room)
        fh=alloc(policy.fhsa_share,fhsa_room)
        if rr or tf or fh:
            result=evaluate(w,dict(rrsp_contribution=rr,tfsa_contribution=tf,fhsa_contribution=fh,rrsp_deduction=rr,fhsa_deduction=fh+r.fhsa_unused))
            if result[0]<x.cash_reserve: raise ArithmeticError('contribution budget violated')
    # Direct transfers consume remaining room; not cash, income or a deduction.
    if policy.fhsa_rrsp_transfer_target and not any(w.values()) and result[0]>=x.cash_reserve and not r.rrsp_unused and r.age_end<=71:
        previous=result[5]
        transfer=min(policy.fhsa_rrsp_transfer_target,fhsa_room-previous.fhsa_contribution,caps['rrsp'])
        if transfer:
            result=evaluate(w,dict(rrsp_contribution=previous.rrsp_contribution,tfsa_contribution=previous.tfsa_contribution,fhsa_contribution=previous.fhsa_contribution,rrsp_deduction=previous.rrsp_deduction,fhsa_deduction=previous.fhsa_deduction,rrsp_to_fhsa=transfer))
    _,funds,reg,inv,tax,tx,tax_inputs,deferred=result
    def pay(due):
        nonlocal funds
        paid=min(funds,due); funds-=paid; return paid
    tax_due=s.tax_arrears+tax.total_income_tax; payroll_due=s.payroll_arrears+tax.payroll.total
    tax_paid=pay(tax_due); payroll_paid=pay(payroll_due); business_paid=pay(business_due)
    rental_operating_paid=max(Z,business_paid-ordinary_business_due)
    rental_arrears_closing=rental_operating_due-rental_operating_paid
    # Stable input order for debt obligations; essentials before discretionary spending.
    debts=[]; debt_paid=interest=shortfall=Z; mortgage_records=[]; debt_records={}
    for d in s.debts:
        if d.mortgage:
            dr=mortgage_year(d.balance,d.annual_rate,d.mortgage,funds)
            shortfall+=dr.due-dr.payment
            debts.append(replace(d,balance=dr.closing,annual_rate=dr.annual_rate,mortgage=dr.terms))
            mortgage_records.append((d.id,dr.months))
        else:
            dr=debt_step(d.balance,d.annual_rate,d.scheduled_payment,funds)
            shortfall+=due_schedule[d.id]-dr.payment
            debts.append(replace(d,balance=dr.closing))
        debt_records[d.id]=dict(opening=d.balance,interest=dr.interest,scheduled_due=due_schedule[d.id],scheduled_paid=dr.payment,closing_before_extra=dr.closing)
        funds-=dr.payment; debt_paid+=dr.payment; interest+=dr.interest
    essential=pay(x.essential_expenses); discretionary=pay(x.discretionary_expenses)
    # Extra debt repayment only from genuine post-settlement surplus. No
    # financing through new asset withdrawals; mortgage privileges are capped.
    extras=[]; extra_paid=Z
    # The same residual pot funds ALL non-registered uses; no sequential percentage.
    # Earmarked property savings remain part of ordinary cash, accessible in distress.
    old_kept=min(earmarked,max(Z,funds-x.cash_reserve))
    can_allocate=not any(w.values()) and not shortfall and not (tax_due-tax_paid or payroll_due-payroll_paid or business_due-business_paid or essential!=x.essential_expenses or discretionary!=x.discretionary_expenses)
    residual=max(Z,funds-x.cash_reserve-old_kept) if can_allocate else Z
    shares=allocation(residual)
    if sum(shares.values(),Z)!=residual: raise ArithmeticError('allocation budget mismatch')
    budget=shares['debt']
    for i in sorted(range(len(debts)),key=lambda i:(-debts[i].annual_rate,debts[i].id)):
        d=debts[i]; cap=d.mortgage.annual_extra_limit if d.mortgage else d.balance
        extra=min(budget,d.balance,cap)
        if extra:
            debts[i]=replace(d,balance=d.balance-extra); budget-=extra; funds-=extra; extra_paid+=extra; extras.append((d.id,extra))
    debt_paid+=extra_paid
    liquid=shares['taxable']; gic=shares['gic']
    if liquid or gic:
        bought=_taxable_adapter.evaluate(purchase=liquid,gic_purchase=gic)
        if bought.income!=inv.income or bought.cash_flow!=inv.cash_flow-liquid-gic:
            raise ArithmeticError('capital purchase changed settled assessment')
        inv=bought; funds-=liquid+gic
    earmark_close=old_kept+shares['property']
    if earmark_close>max(Z,funds-x.cash_reserve):raise ArithmeticError('property cash exceeds excess reserves')
    journal=dict(debt_records=debt_records,rental_gross=rental_gross,rental_current_cost=rental_current_cost,rental_interest_claimed=rental_interest,heloc_interest_claimed=heloc_interest,combined_operating_arrears=business_due-business_paid,rental_operating_due=rental_operating_due,rental_operating_paid=rental_operating_paid,rental_arrears_opening=rental_arrears_opening,rental_arrears_closing=rental_arrears_closing,ordinary_business_arrears=business_due-business_paid-rental_arrears_closing,prior_loss_claim_deferred=deferred,registered_precontribution_budget=contribution_budget,registered_contributions=dict(rrsp=tx.rrsp_contribution,tfsa=tx.tfsa_contribution,fhsa=tx.fhsa_contribution),residual_budget=residual,planned=shares,liquid_purchase=liquid,gic_purchase=gic,extra_debt_paid=extra_paid,unused_debt_budget=budget,property_opening=earmarked,property_released=earmarked-old_kept,property_deposit=shares['property'],property_closing=earmark_close,voluntary_withdrawals=dict(w),retained_unallocated=shares['cash']+budget)
    if liquid+gic+extra_paid+shares['property']+journal['retained_unallocated']!=residual:raise ArithmeticError('capital uses do not reconcile')
    home=grow_balance(s.home_value,x.home_appreciation)
    # No recovery credit for an assessment not confirmed paid. Conservative
    # permanent exclusion of the current vintage, not a full payment allocation model.
    amt_closing=tax.amt.closing if tax.amt else ()
    excluded_amt=Z
    if tax.amt and tax.amt.additional_federal and tax_due!=tax_paid:
        excluded_amt=tax.amt.additional_federal
        amt_closing=tuple(v for v in amt_closing if v.year!=r.year)
    journal.update(amt_credit_excluded_unpaid=excluded_amt,noncapital_opening=noncapital_opening,noncapital_created=getattr(tax,'noncapital_created',Z),noncapital_claim=getattr(tax,'noncapital_claim',Z),noncapital_expired=getattr(tax,'noncapital_expired',Z),noncapital_closing=getattr(tax,'noncapital_closing',()))
    close=AnnualState(reg.next_state,funds,inv.closing,tuple(debts),tax.investment.closing_loss_balance,tax_due-tax_paid,payroll_due-payroll_paid,business_due-business_paid,home,amt_closing,due-settled)
    # Wealth bridge counts expenses actually funded and obligations incurred (not merely paid).
    expected=s.net_worth+x.gis_correction_recognized-settled+external+tax.cwb_cash_total+reg.investment_growth+inv.price_change+inv.distributions-inv.sale_fee-interest-tax.total_personal_charges-essential-discretionary-rental_current_cost
    error=close.comprehensive_net_worth-(expected+s.home_value+home-s.home_value)
    cash_expected=s.cash+inflows+tax.cwb_cash_total+reg.cash_delta+inv.cash_flow-tax_paid-payroll_paid-business_paid-debt_paid-essential-discretionary
    cash_error=close.cash-cash_expected
    if error!=Z or cash_error!=Z or funds<Z: raise ArithmeticError('annual accounting conservation failed')
    return AnnualResult(close,tax,reg,inv,tx,w['taxable'],external,tax_paid,payroll_paid,business_paid,debt_paid,interest,shortfall,essential,discretionary,x.essential_expenses-essential,x.discretionary_expenses-discretionary,max(Z,x.cash_reserve-funds),evaluations,error,cash_error,x.gis_method,tax_inputs=tax_inputs,extra_debt_paid=extra_paid,debt_extra_payments=tuple(extras),mortgage_months=tuple(mortgage_records),planned_registered_draw=planned,home_growth=home-s.home_value,gis_correction_recognized=x.gis_correction_recognized,gis_correction_settled=settled),journal
