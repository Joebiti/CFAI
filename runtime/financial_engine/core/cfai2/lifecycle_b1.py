"""Original lifecycle with explicit business-income overrides, so benefits,
payroll, RRSP room and GIS history see the same realized income."""
from cfai.lifecycle import *
from cfai.lifecycle import _benefits
def project_lifecycle(profile: IntakeProfile,strategy: Strategy,context: LifecycleContext,path: EconomicPath,provider: ParameterProvider,*,end_age=95,_synthetic_settle=None,_employment_override=None,_business_override=None):
    """Preliminary client-specific sequence, restricted to known ordinary cases.
    No final liquidation, no optimality claim. Stop on unsupported financial conditions.
    """
    cs,os=validate(profile,strategy,context); p=profile; b=p.accounts
    if type(end_age) is not int or not 2026-p.birth_year<=end_age<=95: raise ValueError('invalid horizon')
    path.at(p.birth_year+end_age)
    s=AnnualState(from_profile(p,supported_history_confirmed=context.supported_history_confirmed,birthday_jan1=context.birthday_jan1),b.cash,Position(b.taxable,b.taxable_acb),tuple(DebtState(d.id,d.balance,d.annual_rate,d.annual_payment) for d in p.debts),p.capital_loss_carryforward)
    s=replace(s,amt_history=context.opening_amt_history)
    if p.residence:
        h=p.residence; debts=s.debts
        if h.mortgage:
            m=h.mortgage
            debts=debts+(DebtState(m.id,m.balance,m.annual_rate,Z,MortgageTerms(m.monthly_payment,m.amortization_months,m.term_months,m.renewal_rate,m.renewal_term_months,m.annual_extra_limit)),)
        s=replace(s,home_value=h.market_value,debts=debts)
    history={2024:context.income_2024,2025:context.income_2025 if context.income_2025 is not None else p.prior_year_gis_income}
    results=[]; cohorts=(); correction_delta=Z
    cpp_estimate=estimate_cpp(p,strategy,context.cpp_earnings_policy,path,provider) if context.cpp_earnings_policy is not None and cs[0]<=p.birth_year+end_age else None
    for year in range(2026,p.birth_year+end_age+1):
        age=year-p.birth_year; working=p.status!='retired' and age<strategy.retirement_age
        emp=path.nominal(p.employment_income,year,'salary_growth') if working else Z
        if _employment_override is not None:
            emp=_employment_override(year)
            check(emp)
            if not working and emp: raise ValueError('employment override after retirement')
        biz=cents(p.business_net_income*path.factor(year,'business_growth')) if working else Z
        if _business_override is not None:
            biz=_business_override(year)
            if not isinstance(biz,D) or not biz.is_finite() or cents(biz)!=biz or (not working and biz):raise ValueError('invalid business income override')
        with provider.activate(year): pension,method,details=_benefits(p,strategy,context,year,cs,os,history,provider,cpp_estimate)
        recognized=settled=Z
        if context.gis_correction is not None:
            if year==2026:
                try: correction_delta=context.gis_correction.reconcile(context.gis_special_assessments[0],details)
                except ValueError as exc: raise NotImplementedError(f"GIS correction inconsistent with modeled payment records: {exc}") from exc
            elif year>=2027:
                recognized=correction_delta if year==2027 else Z
                settled=context.gis_correction.settlement(year,correction_delta)
                if pension.gis+settled<0: raise NotImplementedError('GIS withholding exceeds annual supplements; cash repayment unsupported')
                pension=replace(pension,gis=pension.gis+settled)
        prb_paid=cohort_payment(cohorts,year,provider.assumptions.benefit_cpi)
        if prb_paid: pension=replace(pension,cpp=pension.cpp+prb_paid)
        pa=path.nominal(context.annual_pension_adjustment_at_base or Z,year,'salary_growth') if working else Z
        x=AnnualInputs(emp,biz,pension,path.nominal(p.annual_essential_expenses if working else p.retirement_expenses,year),path.nominal(p.annual_discretionary_expenses,year) if working else Z,path.nominal(p.cash_reserve,year),Z,Z,provider.limits(year+1),pension_adjustment=pa,rrsp_earned_income=emp+biz if pa else None,self_employed_ei_opt_in=context.self_employed_ei_opt_in and working,gis_method=method,ordinary_amt=context.ordinary_amt,foreign_withholding_rate=context.foreign_withholding_rate)
        if context.gis_correction is not None: x=replace(x,gis_correction_recognized=recognized,gis_correction_settled=settled)
        # Ordinary synthetic single retirement income only: no observed GIS,
        # special statements, correction balances, or cross-border adjustments.
        if (not working and p.marital_status=="single" and not p.dependants and not p.gis.receiving and context.gis_mode=="regular_prior_income" and context.gis_eligibility_confirmed and context.supported_history_confirmed and context.continued_canadian_residence and not context.gis_special_assessments and context.gis_correction is None and context.foreign_withholding_rate is None):
            x=replace(x,ordinary_supplement_repayment=True)
        if context.ordinary_cpp_projection and working:
            months=age_eligible_months(age,p.birth_month)
            if context.prb_policy is not None and context.prb_policy.stopped(year): months=0
            # Only for explicit ordinary projection: uniform employment earnings through the year.
            eligible=cents(emp*D(months)/12) if months<12 else None
            x=replace(x,cpp_projection=CPPProjection(months,p.birth_month),employment_pensionable_earnings=eligible,rrsp_earned_income=emp+biz if eligible is not None else x.rrsp_earned_income)
        gains_details=()
        if context.gains_policy is not None:
            gains,gm,gains_details=gains_for_gis_months(year=year,birth_year=p.birth_year,birth_month=p.birth_month,gis_months=details,policy=context.gains_policy)
            x=replace(x,gains_income=gains,gains_method=gm)
        if context.cwb_policy is not None:
            x=replace(x,cwb_context=context.cwb_policy.context(year,age,emp,biz))
        if context.lift_ordinary_eligible is not None:
            x=replace(x,lift_context=LiftContext(context.lift_ordinary_eligible,Z))
        eq=strategy.equity_working if working else strategy.equity_retired
        if p.residence: x=replace(x,home_appreciation=p.residence.annual_appreciation)
        if year==2026 and p.fhsa_eligible is True and not p.residence: x=replace(x,fhsa_open_eligible=True)
        policy=AnnualPolicy(strategy.withdrawal_policy,strategy.rrsp_share,strategy.tfsa_share,strategy.fhsa_share,strategy.taxable_surplus_share,strategy.debt_surplus_share,path.nominal(strategy.retirement_draw_real,year) if not working and (strategy.retirement_draw_end_age is None or age<strategy.retirement_draw_end_age) else Z,strategy.fhsa_rrsp_transfer_target)
        try:
            if _synthetic_settle is None:
                e=apply_economics(s,x,path,equity=eq)
                r=annual_step(s,e.inputs,policy,parameter_provider=provider)
            else:
                r=_synthetic_settle(s,x,policy,eq)
        except UnsupportedLossSale as exc:
            raise UnsupportedLossSale(f"year={year}; age={age}; {exc}") from exc
        if cpp_estimate is not None and year<cpp_estimate.start_year and r.closing.payroll_arrears: raise NotImplementedError("CPP earnings estimate assumes contributions paid")
        new_prb=None
        if context.prb_policy is not None and working and cs<=(year,1) and not context.prb_policy.stopped(year):
            if r.closing.payroll_arrears: raise NotImplementedError("PRB requires assessed contributions paid")
            if r.tax.payroll.cpp_total>0:
                new_prb=accrue(year=year,earnings=emp+biz,profile=p,policy=context.prb_policy,provider=provider)
                if new_prb.monthly: cohorts=cohorts+(new_prb,)
        # In an explicitly GIS-excluded path, avoid implying an assessed income if arrears prevent assessment.
        try: assessed=modeled_assessable_income(r,emp,biz)
        except NotImplementedError:
            if context.gis_mode!='exclude' and os[0]<=p.birth_year+end_age: raise
            assessed=None
        if assessed is None and context.gis_mode!='exclude' and os[0]<=p.birth_year+end_age: raise NotImplementedError('GIS history unavailable after payroll arrears')
        results.append(LifecycleYear(year,working,eq,assessed,history.get(year-2),history.get(year-1),r,prb_paid,new_prb,details,gains_details,cpp_estimate if cpp_estimate is not None and year==cpp_estimate.start_year else None)); history[year]=assessed;s=r.closing
    return tuple(results)
