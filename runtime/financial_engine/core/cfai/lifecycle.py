"""Restricted single-client retirement lifecycle adapter; annual accounting remains authoritative.
Explicit special GIS statements only; no automatic assessment approval, household or terminal tax.
"""
from dataclasses import dataclass, replace
from decimal import Decimal as D
from .models import Strategy
from .intake import IntakeProfile
from .minimum_tax import AMTVintage, validate_history
from .annual_state import AnnualState, AnnualInputs, AnnualPolicy, AnnualResult, DebtState, annual_step
from .economics import EconomicPath, apply_economics
from .registered import from_profile
from .investments import Position, UnsupportedLossSale
from .retirement import (RetirementIncome, start_month_at_age, month_id, cpp_annual, oas_annual,
                         employer_pension_annual, gis_earnings_exemption, parameters)
from .gis_tables import scheduled_gis_details, GISPaymentMonth
from .gis_assessment import SpecialGISAssessment, ordinary_income
from .gis_reconciliation import GISCorrection
from .cpp_entitlement import CPPEarningsPolicy, CPPEstimate, estimate_cpp
from .parameters import ParameterProvider
from .ledger import cents
from .mortgage import MortgageTerms
from .personal_tax import check, LiftContext
from .payroll import CPPProjection, age_eligible_months
from .prb import PRBAccrual
from .prb_lifecycle import PRBLifecyclePolicy, accrue, cohort_payment
from .benefit_lifecycle import CWBPolicy, GainsPolicy, GainsPaymentMonth, gains_for_gis_months
Z=D(0)

@dataclass(frozen=True)
class LifecycleContext:
    # Explicit scenario attestations; do not infer actual eligibility from age.
    supported_history_confirmed: bool
    continued_canadian_residence: bool
    gis_mode: str # exclude | regular_prior_income
    income_2024: D | None=None
    income_2025: D | None=None
    gis_future_policy: str='reject'
    employer_pension_credit_eligible: bool=False
    self_employed_ei_opt_in: bool=False
    birthday_jan1: bool=False
    gis_eligibility_confirmed: bool=False
    observed_full_oas_confirmed: bool=False
    annual_pension_adjustment_at_base: D | None=None
    ordinary_cpp_projection: bool=False # explicit modelled earnings, no T4 overpayment
    prb_policy: PRBLifecyclePolicy | None=None
    gis_special_assessments: tuple[SpecialGISAssessment,...]=()
    cwb_policy: CWBPolicy | None=None
    gains_policy: GainsPolicy | None=None
    lift_ordinary_eligible: bool | None=None # explicit ordinary single LIFT attestation
    ordinary_amt: bool=False
    opening_amt_history: tuple[AMTVintage,...]=()
    foreign_withholding_rate: D | None=None
    cpp_earnings_policy: CPPEarningsPolicy | None=None
    gis_correction: GISCorrection | None=None
    def __post_init__(self):
        if self.cpp_earnings_policy is not None and not isinstance(self.cpp_earnings_policy,CPPEarningsPolicy): raise ValueError("invalid CPP earnings policy")
        if self.gis_correction is not None:
            if not isinstance(self.gis_correction,GISCorrection) or len(self.gis_special_assessments)!=1 or self.gains_policy is not None: raise ValueError("GIS correction requires one original special statement and no GAINS")
            a=self.gis_special_assessments[0]; b=self.gis_correction.corrected
            if (a.period_start_year,a.event_year,a.event_month,a.event)!=(b.period_start_year,b.event_year,b.event_month,b.event): raise ValueError("GIS correction must identify original event")
        if type(self.ordinary_amt) is not bool or (self.opening_amt_history and not self.ordinary_amt): raise ValueError("explicit ordinary AMT mode required")
        validate_history(self.opening_amt_history,2026)
        if self.foreign_withholding_rate is not None:
            check(self.foreign_withholding_rate)
            if not self.ordinary_amt or self.foreign_withholding_rate>D(".15"): raise ValueError("foreign withholding requires AMT mode and rate <= 15%")
        for v in (self.supported_history_confirmed,self.continued_canadian_residence,self.employer_pension_credit_eligible,self.self_employed_ei_opt_in,self.birthday_jan1,self.gis_eligibility_confirmed,self.observed_full_oas_confirmed,self.ordinary_cpp_projection):
            if type(v) is not bool: raise ValueError('explicit context flags required')
        if self.lift_ordinary_eligible is not None and type(self.lift_ordinary_eligible) is not bool: raise ValueError("explicit LIFT eligibility required")
        if self.cwb_policy is not None and not isinstance(self.cwb_policy,CWBPolicy): raise ValueError("invalid CWB policy")
        if self.gains_policy is not None:
            if not isinstance(self.gains_policy,GainsPolicy) or self.gis_mode!="regular_prior_income": raise ValueError("GAINS requires ordinary GIS assessment")
            if self.gis_special_assessments: raise NotImplementedError("GAINS special estimates require separate provincial rules")
        if self.prb_policy is not None and (not isinstance(self.prb_policy,PRBLifecyclePolicy) or not self.ordinary_cpp_projection): raise ValueError('PRB requires explicit ordinary CPP projection')
        if self.supported_history_confirmed is not True: raise ValueError('supported financial history must be confirmed')
        if self.gis_mode not in ('exclude','regular_prior_income') or self.gis_future_policy not in ('reject','indexed_q4'): raise ValueError('invalid GIS policy')
        if self.gis_mode=='regular_prior_income' and not self.gis_eligibility_confirmed: raise ValueError('confirm ordinary GIS eligibility, including residency and no sponsorship')
        if type(self.gis_special_assessments) is not tuple or any(not isinstance(a,SpecialGISAssessment) for a in self.gis_special_assessments): raise ValueError('invalid GIS special statements')
        if self.gis_special_assessments and self.gis_mode!='regular_prior_income': raise ValueError('special statements require GIS assessment enabled')
        if len({a.period_start_year for a in self.gis_special_assessments})!=len(self.gis_special_assessments): raise ValueError('duplicate payment period statements')
        # Actual historical, explicitly accepted statements only. Future strategy-dependent claims are not inferred.
        if any(a.event_year>2026 or a.period_start_year>2026 or (a.event_year==2026 and self.gis_correction is None) for a in self.gis_special_assessments): raise NotImplementedError('future or current simulated events require endogenous assessment and reconciliation')
        for v in (self.income_2024,self.income_2025,self.annual_pension_adjustment_at_base):
            if v is not None: check(v)

@dataclass(frozen=True)
class LifecycleYear:
    year: int
    working: bool
    equity: D
    assessed_income: D | None
    gis_income_two_years_ago: D | None
    gis_income_previous_year: D | None
    annual: AnnualResult
    prb_paid: D = Z
    prb_accrued: PRBAccrual | None = None
    gis_months: tuple[GISPaymentMonth,...] = ()
    gains_months: tuple[GainsPaymentMonth,...] = ()
    cpp_estimate: CPPEstimate | None = None


def _start(p,benefit,age):
    b=getattr(p,benefit); s=start_month_at_age(p.birth_year,p.birth_month,age)
    if b.receiving:
        if (b.start_year,b.start_month)!=s: raise ValueError(f'existing {benefit} commencement is fixed; unsupported off-birthday history')
        if b.monthly_amount is None or b.start_year>=2026: raise ValueError(f'existing {benefit} requires observed January 2026 amount and prior commencement')
    elif s<(2026,1): raise ValueError(f'past {benefit} start age cannot be chosen')
    return s


def validate(p, strategy, ctx):
    if p.marital_status not in ('single','divorced','widowed') or p.dependants: raise NotImplementedError('household and dependant integration pending')
    if p.status=='mixed' or (p.employment_income and p.business_net_income):
        if not ctx.ordinary_cpp_projection: raise NotImplementedError('mixed earnings require explicit ordinary CPP projection')
        if p.business_net_income<0 or ctx.self_employed_ei_opt_in: raise NotImplementedError('mixed business loss or EI reconciliation pending')
    if p.status=='retired' and (p.employment_income or p.business_net_income): raise NotImplementedError('working retiree pending')
    if not p.retirement_age_min<=strategy.retirement_age<=p.retirement_age_max: raise ValueError('retirement age outside profile bounds')
    if any(not p.equity_min<=v<=p.equity_max for v in (strategy.equity_working,strategy.equity_retired)): raise ValueError('equity outside profile bounds')
    if strategy.fhsa_share or strategy.fhsa_rrsp_transfer_target:
        if p.accounts.fhsa_open_year is None:
            if p.fhsa_eligible is not True or p.residence or not ctx.continued_canadian_residence or 2026-p.birth_year>71:
                raise ValueError('FHSA opening requires confirmed eligibility, age and no existing principal residence')
        elif p.accounts.fhsa_closed or p.accounts.fhsa_contributions_blocked:
            raise ValueError('FHSA allocation requires active participation room policy')
    if p.accounts.taxable and p.accounts.taxable_acb is None: raise ValueError('missing ACB')
    if p.capital_loss_carryforward is None or p.tuition_carryforward_federal is None: raise ValueError('confirm tax carryforwards')
    if p.tuition_carryforward_federal: raise NotImplementedError('tuition carryforward pending')
    if p.employer_pension_annual is None: raise ValueError('confirm employer pension')
    if p.employer_pension_annual and (p.pension_start_age is None or p.pension_indexation is None): raise ValueError('pension timing/indexation missing')
    if ctx.gis_mode=='regular_prior_income' and p.oas.receiving and not ctx.observed_full_oas_confirmed: raise ValueError('verify existing full OAS entitlement before GIS assessment')
    if p.employer_pension_annual and p.status!='retired' and ctx.annual_pension_adjustment_at_base is None: raise ValueError('explicit pension adjustment assumption required for working pension-plan members')
    if ctx.gains_policy is not None:
        from .parameters import baseline
        if strategy.oas_age!=65: raise NotImplementedError('GAINS lifecycle requires ordinary nondeferred full OAS')
        if p.oas.receiving:
            band='oas_75' if month_id(2026,1)>=month_id(p.birth_year,p.birth_month)+75*12+1 else 'oas_65'
            if p.oas.monthly_amount!=D(baseline('retirement')[band][0]): raise NotImplementedError('GAINS requires observed ordinary full OAS amount')
    if p.gis.receiving: raise NotImplementedError('observed GIS history requires explicit entitlement reconciliation')
    if p.oas_residency_years is None or not ctx.continued_canadian_residence: raise NotImplementedError('ordinary continuous-residence scenario required')
    if ctx.cpp_earnings_policy is not None: ctx.cpp_earnings_policy.validate(p,strategy,ctx)
    if not p.cpp.receiving and p.cpp_monthly_at_65 is None and ctx.cpp_earnings_policy is None: raise ValueError('CPP age-65 estimate required')
    if ctx.income_2025 is not None and p.prior_year_gis_income is not None and ctx.income_2025!=p.prior_year_gis_income: raise ValueError('conflicting 2025 GIS income')
    # Whole calendar retirement year (no earnings in retirement year); early CPP while working omitted PRB is disallowed.
    cs=_start(p,'cpp',strategy.cpp_age); os=_start(p,'oas',strategy.oas_age)
    if p.status!='retired' and cs[0]<p.birth_year+strategy.retirement_age and ctx.prb_policy is None: raise NotImplementedError('working while receiving CPP requires PRB model')
    if ctx.prb_policy is not None:
        if ctx.birthday_jan1 != (p.birth_month==1 and ctx.prb_policy.birth_day==1): raise ValueError('birth day and January 1 flag disagree')
        ctx.prb_policy.validate(p,strategy,cs)
    return cs,os


def _benefits(p,strategy,ctx,year,cs,os,history,provider,cpp_estimate=None):
    age=year-p.birth_year; rp=parameters(year)
    cpp=Z if ctx.cpp_earnings_policy is not None and year<cs[0] else cpp_estimate.annual(year,provider.assumptions.benefit_cpi) if cpp_estimate is not None else cpp_annual(year=year,start_year=cs[0],start_month=cs[1],index_multiplier=(1+provider.assumptions.benefit_cpi)**(year-2026),**({'current_monthly':p.cpp.monthly_amount} if p.cpp.receiving else {'monthly_at_65':p.cpp_monthly_at_65,'offset_months':12*(strategy.cpp_age-65)}))
    # Existing OAS is observed January 2026 (gross). Preserve ratio against applicable age band.
    full=False
    if p.oas.receiving:
        birth=month_id(p.birth_year,p.birth_month); anchor_band='oas_75' if month_id(2026,1)>=birth+75*12+1 else 'oas_65'
        from .parameters import baseline
        anchor=D(baseline('retirement')[anchor_band][0]); ratio=p.oas.monthly_amount/anchor
        oas=sum((cents(D(rp['oas_75' if month_id(year,m)>=birth+75*12+1 else 'oas_65'][(m-1)//3])*ratio) for m in range(1,13)),Z)
        full=ctx.observed_full_oas_confirmed and ratio>=1 and p.oas_residency_years>=40
    else:
        # p.residency is treated as completed years at 2026 birthday; accrue one year per birthday.
        current_age=2026-p.birth_year
        def residence_at(a): return min(a-18,p.oas_residency_years+a-current_age)
        at_start=residence_at(strategy.oas_age)
        # Avoid inventing late qualification or a historical residence trajectory.
        if at_start<10 or residence_at(65)<10: raise NotImplementedError('late or ineligible OAS qualification needs verified dates')
        kw={}
        if strategy.oas_age>65:
            rq=residence_at(65); q=start_month_at_age(p.birth_year,p.birth_month,65)
            kw=dict(qualification_year=q[0],qualification_month=q[1],residence_years_at_qualification=rq)
            if rq<40<=at_start:
                fq=start_month_at_age(p.birth_year,p.birth_month,65+40-rq)
                kw.update(full_qualification_year=fq[0],full_qualification_month=fq[1])
        oas=oas_annual(year=year,birth_year=p.birth_year,birth_month=p.birth_month,start_year=os[0],start_month=os[1],residence_years_at_start=at_start,resident_eligible=True,**kw)
        full=at_start>=40
    pension=Z
    if p.employer_pension_annual:
        s=start_month_at_age(p.birth_year,p.birth_month,p.pension_start_age)
        pension=employer_pension_annual(year=year,start_year=s[0],start_month=s[1],annual_at_start=p.employer_pension_annual,indexation=p.pension_indexation)
    gis=Z; details=(); method='excluded_scenario' if ctx.gis_mode=='exclude' else 'ineligible'
    if ctx.gis_mode=='regular_prior_income' and oas:
        gis,method,details=scheduled_gis_details(year=year,category='single',full_oas=full,eligible=True,start_year=os[0],start_month=os[1],income_two_years_ago=history.get(year-2),income_previous_year=history.get(year-1),future_policy=ctx.gis_future_policy,special_assessments=(ctx.gis_correction.corrected,) if ctx.gis_correction is not None and year>=2027 else ctx.gis_special_assessments)
    return RetirementIncome(age,cpp,oas,gis,pension,employer_pension_credit_eligible=ctx.employer_pension_credit_eligible),method,details


def modeled_assessable_income(result, employment, business):
    """Ordinary modeled GIS income; tax net before floor less excluded benefits,
    remaining payroll deductions, earnings exemption and excess dividend credit adjustment.
    This is actual modeled income, distinct from a special statement.
    Actual contributions paid assumed: arrears are unsupported for this calculation.
    """
    t=result.tax; p=t.payroll
    if result.closing.payroll_arrears: raise NotImplementedError('GIS income with unpaid contributions needs actual amounts paid')
    return ordinary_income(raw_tax_net_income=t.net_income_before_floor,excluded_benefits=t.retirement.oas+t.retirement.gis+t.gains_income,
                           employment=employment,business=business,employee_cpp=p.employee_cpp_total,self_cpp=p.self_employed_cpp_total,
                           employee_ei=p.employee_ei,self_ei=p.self_employed_ei,already_deducted_cpp=p.cpp_deduction,
                           dividend_credit=t.investment.federal_dividend_credit,
                           federal_tax_before_dividend=max(Z,t.tax.federal_gross-t.tax.federal_credit))



def project_lifecycle(profile: IntakeProfile,strategy: Strategy,context: LifecycleContext,path: EconomicPath,provider: ParameterProvider,*,end_age=95,_synthetic_settle=None,_employment_override=None):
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
            if context.gis_mode!='exclude': raise
            assessed=None
        if assessed is None and context.gis_mode!='exclude': raise NotImplementedError('GIS history unavailable after payroll arrears')
        results.append(LifecycleYear(year,working,eq,assessed,history.get(year-2),history.get(year-1),r,prb_paid,new_prb,details,gains_details,cpp_estimate if cpp_estimate is not None and year==cpp_estimate.start_year else None)); history[year]=assessed;s=r.closing
    return tuple(results)
