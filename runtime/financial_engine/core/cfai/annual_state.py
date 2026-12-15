"""Annual settlement, composing the authoritative financial kernels.
Restricted one-year model; see docs/annual_state.md for assumptions and exclusions.
"""
from dataclasses import dataclass, replace
from decimal import Decimal as D, ROUND_DOWN
from typing import Literal
from .ledger import cents, grow_balance, debt_step
from .mortgage import MortgageTerms, MortgageMonth, mortgage_year
from .registered import RegisteredState, Transactions, Limits, RegisteredResult, step, money, rrif_factor, FH
from .investments import Position, Distributions, InvestmentStep, investment_step
from .retirement import RetirementIncome
from .minimum_tax import AMTVintage, validate_history
from .annual_income import annual_income, AnnualIncomeResult
from .payroll import full_year_coverage, CPPProjection, validate_projection_age
from .personal_tax import LiftContext
from .worker_benefit import CWBContext
from .parameters import ParameterProvider, ACTIVE

Z = D('0.00')
ONE = D(1)
ORDERS = {
    'taxable_first': ('taxable','rrsp','rrif','tfsa','fhsa'),
    'registered_first': ('rrsp','rrif','taxable','tfsa','fhsa'),
    'tfsa_first': ('tfsa','taxable','rrsp','rrif','fhsa'),
}

def total(xs): return sum(xs,Z)
def rate(x, minimum=-ONE):
    if not isinstance(x,D) or not x.is_finite() or x<minimum: raise ValueError('invalid rate')
    return x

@dataclass(frozen=True)
class DebtState:
    id: str
    balance: D
    annual_rate: D
    scheduled_payment: D
    mortgage: MortgageTerms | None = None
    def __post_init__(self):
        if not isinstance(self.id,str) or not self.id: raise ValueError('debt id required')
        money(self.balance); money(self.scheduled_payment); rate(self.annual_rate,Z)
        if self.mortgage is not None and self.scheduled_payment: raise ValueError("mortgage uses monthly payment only")

@dataclass(frozen=True)
class AnnualState:
    registered: RegisteredState
    cash: D
    taxable: Position = Position(Z,Z) # single identical-property pool
    debts: tuple[DebtState,...] = ()
    capital_loss_balance: D = Z
    tax_arrears: D = Z
    payroll_arrears: D = Z
    business_arrears: D = Z
    home_value: D = Z
    amt_history: tuple[AMTVintage,...] = ()
    gis_correction_balance: D = Z # positive receivable, negative payable
    def __post_init__(self):
        for x in (self.cash,self.capital_loss_balance,self.tax_arrears,self.payroll_arrears,self.business_arrears,self.home_value): money(x)
        if not isinstance(self.gis_correction_balance,D) or not self.gis_correction_balance.is_finite() or cents(self.gis_correction_balance)!=self.gis_correction_balance: raise ValueError("signed GIS cents required")
        validate_history(self.amt_history,self.registered.year)
        if len({d.id for d in self.debts})!=len(self.debts): raise ValueError('duplicate debt id')
    @property
    def liabilities(self): return total(d.balance for d in self.debts)+self.tax_arrears+self.payroll_arrears+self.business_arrears+max(Z,-self.gis_correction_balance)
    @property
    def net_worth(self): return self.cash+self.registered.total+self.taxable.value+max(Z,self.gis_correction_balance)-self.liabilities
    @property
    def comprehensive_net_worth(self): return self.net_worth+self.home_value

@dataclass(frozen=True)
class AnnualInputs:
    employment_income: D
    business_net_income: D
    retirement: RetirementIncome # no RRIF withdrawals here; computed by account engine
    essential_expenses: D
    discretionary_expenses: D
    cash_reserve: D
    registered_return: D
    taxable_price_return: D
    next_limits: Limits
    distributions: Distributions = Distributions()
    other_cash_income: D = Z # taxable ordinary income only; not duplicated in retirement
    pension_adjustment: D = Z
    rrsp_earned_income: D | None = None # explicit override for nonstandard cases
    self_employed_ei_opt_in: bool = False
    elected_stop_cpp: bool = False
    employment_pensionable_earnings: D | None = None
    employment_insurable_earnings: D | None = None
    eligible_reduction_dependants: int = 0
    taxable_loss_eligible: bool = False
    gis_method: Literal['not_received','observed','verified_table','approximation','caller_supplied_table','approximate_not_statutory','ineligible','excluded_scenario','special_assessment_2026','special_assessment_projected'] = 'not_received'
    lift_context: LiftContext | None = None
    economic_digest: str | None = None # attached by economic scenario adapter
    cwb_context: CWBContext | None = None # annual accrual; optional actual valid advances
    cpp_projection: CPPProjection | None = None
    gains_income: D = Z
    gains_method: str = "not_assessed"
    home_appreciation: D = Z
    fhsa_open_eligible: bool = False
    ordinary_amt: bool = False
    foreign_withholding_rate: D | None = None
    gis_correction_recognized: D = Z
    gis_correction_settled: D = Z # included in retirement.gis (net supplements)
    ordinary_supplement_repayment: bool = False # restricted candidate ordinary worksheet
    def __post_init__(self):
        if type(self.ordinary_supplement_repayment) is not bool: raise ValueError("explicit repayment policy required")
        if self.ordinary_supplement_repayment and (self.gis_correction_recognized or self.gis_correction_settled or self.gis_method.startswith("special_assessment") or self.foreign_withholding_rate is not None or self.eligible_reduction_dependants):
            raise ValueError("ordinary repayment policy excludes corrections, special assessment, FTC and dependants")
        for x in (self.employment_income,self.essential_expenses,self.discretionary_expenses,self.cash_reserve,self.other_cash_income,self.pension_adjustment,self.gains_income): money(x)
        if not isinstance(self.business_net_income,D) or cents(self.business_net_income)!=self.business_net_income: raise ValueError('signed cents business income required')
        for v in (self.gis_correction_recognized,self.gis_correction_settled):
            if not isinstance(v,D) or not v.is_finite() or cents(v)!=v: raise ValueError("signed GIS cents required")
        if self.retirement.gis-self.gis_correction_settled<0: raise ValueError("negative ordinary GIS payment")
        rate(self.registered_return); rate(self.taxable_price_return); rate(self.home_appreciation)
        if self.gains_method not in ('not_assessed','ineligible','attested_payment','published_2026','projected_frozen_q4') or (self.gains_income and self.gains_method not in ('attested_payment','published_2026','projected_frozen_q4')): raise ValueError('explicit GAINS provenance required')
        if self.retirement.rrif_withdrawals: raise ValueError('RRIF withdrawals computed internally')
        if self.gis_method not in ('not_received','observed','verified_table','approximation','caller_supplied_table','approximate_not_statutory','ineligible','excluded_scenario','special_assessment_2026','special_assessment_projected') or (self.retirement.gis and self.gis_method in ('not_received','ineligible','excluded_scenario')): raise ValueError('explicit GIS provenance required')
        for x in (self.self_employed_ei_opt_in,self.elected_stop_cpp,self.taxable_loss_eligible,self.fhsa_open_eligible):
            if type(x) is not bool: raise ValueError('explicit boolean required')

@dataclass(frozen=True)
class AnnualPolicy:
    withdrawal_policy: str = 'taxable_first'
    rrsp_share: D = Z
    tfsa_share: D = Z
    fhsa_share: D = Z
    taxable_surplus_share: D = Z # fraction of residual post-settlement cash above reserve
    debt_surplus_share: D = Z
    retirement_draw_target: D = Z
    fhsa_rrsp_transfer_target: D = Z
    def __post_init__(self):
        money(self.retirement_draw_target); money(self.fhsa_rrsp_transfer_target)
        if rate(self.debt_surplus_share,Z)>ONE: raise ValueError("debt surplus share exceeds 1")
        if self.withdrawal_policy not in ORDERS: raise ValueError('unknown withdrawal policy')
        for x in (self.rrsp_share,self.tfsa_share,self.fhsa_share): rate(x,Z)
        if self.rrsp_share+self.tfsa_share+self.fhsa_share>ONE: raise ValueError('shares exceed 1')
        if rate(self.taxable_surplus_share,Z)>ONE: raise ValueError('taxable surplus share exceeds 1')

@dataclass(frozen=True)
class AnnualResult:
    closing: AnnualState
    tax: AnnualIncomeResult
    registered_result: RegisteredResult
    investment_result: InvestmentStep
    transactions: Transactions
    gross_taxable_sale: D
    external_income: D # signed, net business earnings included
    tax_paid: D
    payroll_paid: D
    business_cost_paid: D
    debt_paid: D
    debt_interest: D
    debt_payment_shortfall: D
    essential_paid: D
    discretionary_paid: D
    unmet_essential: D
    unmet_discretionary: D
    reserve_shortfall: D
    tax_evaluations: int
    reconciliation_error: D
    cash_reconciliation_error: D
    gis_method: str
    parameter_digest: str | None = None
    parameter_status: str = "baseline_restricted"
    economic_digest: str | None = None
    gains_method: str = "not_assessed"
    tax_inputs: tuple[tuple[str, object], ...] = () # final assessment inputs, immutable audit record
    extra_debt_paid: D = Z
    debt_extra_payments: tuple[tuple[str,D],...] = ()
    mortgage_months: tuple[tuple[str,tuple[MortgageMonth,...]],...] = ()
    planned_registered_draw: D = Z
    home_growth: D = Z
    gis_correction_recognized: D = Z
    gis_correction_settled: D = Z
    @property
    def unmet_expenses(self): return self.unmet_essential+self.unmet_discretionary
    @property
    def fully_funded(self):
        return not (self.unmet_expenses or self.debt_payment_shortfall or self.closing.tax_arrears or self.closing.payroll_arrears or self.closing.business_arrears)


def annual_step(s: AnnualState, x: AnnualInputs, policy: AnnualPolicy = AnnualPolicy(), *, parameter_provider: ParameterProvider | None = None, _tax_assessor=None) -> AnnualResult:
    """Explicit scenario opt-in for future years; validate next-year room schedule."""
    if parameter_provider is None:
        if s.registered.year != 2026: raise ValueError('2026 only without explicit parameter provider')
        if ACTIVE.get() is not None: raise ValueError('annual_step requires explicit provider, not ambient scope')
        return replace(_annual_step(s,x,policy,_tax_assessor=_tax_assessor),economic_digest=x.economic_digest,gains_method=x.gains_method)
    if not isinstance(parameter_provider,ParameterProvider): raise ValueError('invalid parameter provider')
    if x.next_limits != parameter_provider.limits(s.registered.year+1):
        raise ValueError('next-year limits disagree with parameter scenario')
    with parameter_provider.activate(s.registered.year) as snapshot:
        result=_annual_step(s,x,policy,_tax_assessor=_tax_assessor)
        return replace(result,parameter_digest=snapshot.digest,parameter_status=snapshot.status,economic_digest=x.economic_digest,gains_method=x.gains_method)


def _annual_step(s: AnnualState, x: AnnualInputs, policy: AnnualPolicy, *, _taxable_adapter=None, _tax_assessor=None) -> AnnualResult:
    """Pure annual transition; no implicit borrowing. Explicit parameter scenario required beyond 2026.
    Reserve is a soft target; expenses take precedence if all assets exhausted.
    Tax-aware cent bisection finds a sufficient withdrawal, not guaranteed global
    cent-minimum due to tax rounding. One pool; unsupported loss sales fail loudly.
    """
    assessor=annual_income if _tax_assessor is None else _tax_assessor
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
    mandatory=Z if r.rrif_open_year is None or r.rrif_open_year==r.year else cents(r.rrif*rrif_factor(r.rrif_age_start))
    caps={'rrsp':grow_balance(r.rrsp,x.registered_return),'tfsa':grow_balance(r.tfsa,x.registered_return),
          'rrif':grow_balance(r.rrif-mandatory,x.registered_return),'fhsa':grow_balance(r.fhsa,x.registered_return),
          'taxable':grow_balance(s.taxable.value,x.taxable_price_return) if _taxable_adapter is None else _taxable_adapter.sale_capacity}
    open_fhsa=bool(r.fhsa_open_year is None and x.fhsa_open_eligible and (policy.fhsa_share or policy.fhsa_rrsp_transfer_target))
    fhsa_room=FH if open_fhsa else r.fhsa_room
    due_schedule={d.id: mortgage_year(d.balance,d.annual_rate,d.mortgage).due if d.mortgage else min(d.balance+cents(d.balance*d.annual_rate),d.scheduled_payment) for d in s.debts}
    debt_due=total(due_schedule.values())
    external=x.employment_income+x.business_net_income+x.retirement.gross+x.other_cash_income+x.gains_income
    inflows=x.employment_income+max(Z,x.business_net_income)+x.retirement.gross+x.other_cash_income+x.gains_income
    business_due=s.business_arrears+max(Z,-x.business_net_income)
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
        reg=step(r,tx,annual_return=x.registered_return,available_cash=available,earned_income=earned,pension_adjustment=x.pension_adjustment,next_limits=x.next_limits,fhsa_open_eligible=x.fhsa_open_eligible)
        retire=replace(x.retirement,rrif_withdrawals=reg.mandatory_rrif+tx.rrif_extra_withdrawal)
        kwargs=dict(employment_income=x.employment_income,business_net_income=x.business_net_income,other_ordinary_income=x.other_cash_income+reg.taxable_withdrawals-retire.rrif_withdrawals,cpp_coverage=coverage,self_employed_ei_opt_in=x.self_employed_ei_opt_in,other_net_income_deductions=reg.deductions,employment_pensionable_earnings=x.employment_pensionable_earnings,employment_insurable_earnings=x.employment_insurable_earnings,eligible_reduction_dependants=x.eligible_reduction_dependants,investment_income=inv.income,prior_capital_loss_balance=s.capital_loss_balance,retirement=retire,year=r.year,lift_context=x.lift_context,cwb_context=x.cwb_context,cpp_projection=x.cpp_projection,gains_income=x.gains_income,ordinary_amt=x.ordinary_amt,amt_history=s.amt_history,foreign_withholding_rate=x.foreign_withholding_rate)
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
            reg=step(r,tx,annual_return=x.registered_return,available_cash=available,earned_income=earned,pension_adjustment=x.pension_adjustment,next_limits=x.next_limits,fhsa_open_eligible=x.fhsa_open_eligible)
            kwargs['other_net_income_deductions']=reg.deductions
            tax=assessor(**kwargs); evaluations+=1
        claim=min(s.capital_loss_balance,tax.investment.taxable_capital_gain,tax.taxable_income)
        if claim:
            tax=assessor(**kwargs,prior_capital_loss_claim=claim); evaluations+=1
        funds=available+reg.cash_delta+tax.cwb_cash_total
        surplus=funds-tax.total_personal_charges-old_charges-non_tax_due
        return surplus, funds, reg, inv, tax, tx, tuple(sorted({**kwargs, "prior_capital_loss_claim":claim}.items()))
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
    if not any(w.values()) and result[0]>x.cash_reserve:
        budget=max(Z,result[0]-x.cash_reserve-result[4].cwb_cash_total)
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
    _,funds,reg,inv,tax,tx,tax_inputs=result
    def pay(due):
        nonlocal funds
        paid=min(funds,due); funds-=paid; return paid
    tax_due=s.tax_arrears+tax.total_income_tax; payroll_due=s.payroll_arrears+tax.payroll.total
    tax_paid=pay(tax_due); payroll_paid=pay(payroll_due); business_paid=pay(business_due)
    # Stable input order for debt obligations; essentials before discretionary spending.
    debts=[]; debt_paid=interest=shortfall=Z; mortgage_records=[]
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
        funds-=dr.payment; debt_paid+=dr.payment; interest+=dr.interest
    essential=pay(x.essential_expenses); discretionary=pay(x.discretionary_expenses)
    # Extra debt repayment only from genuine post-settlement surplus. No
    # financing through new asset withdrawals; mortgage privileges are capped.
    extras=[]; extra_paid=Z
    if not any(w.values()) and not shortfall and policy.debt_surplus_share:
        budget=(max(Z,funds-x.cash_reserve)*policy.debt_surplus_share).quantize(D('.01'),rounding=ROUND_DOWN)
        for i in sorted(range(len(debts)),key=lambda i:(-debts[i].annual_rate,debts[i].id)):
            d=debts[i]; cap=d.mortgage.annual_extra_limit if d.mortgage else d.balance
            extra=min(budget,d.balance,cap)
            if extra:
                debts[i]=replace(d,balance=d.balance-extra); budget-=extra; funds-=extra; extra_paid+=extra; extras.append((d.id,extra))
    debt_paid+=extra_paid
    # Residual cash investment takes place AFTER all obligations and registered
    # allocations. No current-year return or tax deduction on a new purchase.
    # No voluntary withdrawal followed by an allocation in the same year.
    if not any(w.values()) and policy.taxable_surplus_share:
        purchase=(max(Z,funds-x.cash_reserve)*policy.taxable_surplus_share).quantize(D('.01'),rounding=ROUND_DOWN)
        if purchase:
            if _taxable_adapter is None and not inv.closing.value and inv.closing.acb:
                raise NotImplementedError('taxable purchase into a zero-value pool with unresolved ACB')
            # Distributions have already been included in cash and tax. Buying
            # units from that fungible cash is a purchase, not another distribution.
            bought=(investment_step(s.taxable,price_return=x.taxable_price_return,
                distributions=x.distributions,purchase=purchase,loss_eligible=x.taxable_loss_eligible)
                if _taxable_adapter is None else _taxable_adapter.evaluate(purchase=purchase))
            if bought.income!=inv.income or bought.cash_flow!=inv.cash_flow-purchase:
                raise ArithmeticError('taxable purchase changed settled assessment')
            inv=bought; funds-=purchase
    home=grow_balance(s.home_value,x.home_appreciation)
    if tax.amt and tax.amt.additional_federal and tax_due!=tax_paid:
        raise NotImplementedError("unpaid AMT requires payment-linked carryforward ledger")
    close=AnnualState(reg.next_state,funds,inv.closing,tuple(debts),tax.investment.closing_loss_balance,tax_due-tax_paid,payroll_due-payroll_paid,business_due-business_paid,home,tax.amt.closing if tax.amt else (),due-settled)
    # Wealth bridge counts expenses actually funded and obligations incurred (not merely paid).
    expected=s.net_worth+x.gis_correction_recognized-settled+external+tax.cwb_cash_total+reg.investment_growth+inv.price_change+inv.distributions-interest-tax.total_personal_charges-essential-discretionary
    error=close.comprehensive_net_worth-(expected+s.home_value+home-s.home_value)
    cash_expected=s.cash+inflows+tax.cwb_cash_total+reg.cash_delta+inv.cash_flow-tax_paid-payroll_paid-business_paid-debt_paid-essential-discretionary
    cash_error=close.cash-cash_expected
    if error!=Z or cash_error!=Z or funds<Z: raise ArithmeticError('annual accounting conservation failed')
    return AnnualResult(close,tax,reg,inv,tx,w['taxable'],external,tax_paid,payroll_paid,business_paid,debt_paid,interest,shortfall,essential,discretionary,x.essential_expenses-essential,x.discretionary_expenses-discretionary,max(Z,x.cash_reserve-funds),evaluations,error,cash_error,x.gis_method,tax_inputs=tax_inputs,extra_debt_paid=extra_paid,debt_extra_payments=tuple(extras),mortgage_months=tuple(mortgage_records),planned_registered_draw=planned,home_growth=home-s.home_value,gis_correction_recognized=x.gis_correction_recognized,gis_correction_settled=settled)
