"""Compose existing personal tax kernel with payroll contributions exactly once."""
from dataclasses import dataclass, replace
from decimal import Decimal as D
from .payroll import payroll, PayrollResult, Coverage, CPPProjection
from .personal_tax import personal_tax, PersonalTaxResult, check, LiftContext, lift_credit
from .minimum_tax import AMTVintage, AMTResult, ForeignTaxResult, settle_amt, foreign_credits
from .ledger import cents
from .worker_benefit import CWBContext, basic_cwb, settle_cwb
from .investments import InvestmentIncome, InvestmentTax, investment_tax
from .retirement import RetirementIncome, retirement_credit_bases, oas_recovery, parameters as retirement_parameters

ZERO = D('0.00')

@dataclass(frozen=True)
class AnnualIncomeResult:
    gross_ordinary_income: D
    net_income_before_floor: D
    net_income: D
    taxable_income: D
    payroll: PayrollResult
    tax: PersonalTaxResult
    investment: InvestmentTax | None = None
    investment_cash_income: D = ZERO
    retirement: RetirementIncome | None = None
    oas_recovery_tax: D = ZERO
    net_income_before_repayment: D = ZERO
    refundable_cwb: D = ZERO
    cwb_status: str = "not_assessed"
    gains_income: D = ZERO
    cwb_advances_received: D = ZERO
    cwb_line41500: D = ZERO
    amt: AMTResult | None = None
    foreign_tax: ForeignTaxResult | None = None
    @property
    def canadian_income_tax(self):
        return self.tax.combined + self.oas_recovery_tax
    @property
    def cwb_cash_total(self):
        return self.refundable_cwb+self.cwb_advances_received-self.cwb_line41500
    @property
    def cwb_residual_credit(self):
        return self.refundable_cwb-self.cwb_line41500
    @property
    def total_income_tax(self):
        return self.canadian_income_tax + (self.foreign_tax.withholding if self.foreign_tax else ZERO)
    @property
    def total_personal_charges(self):
        return self.payroll.total + self.total_income_tax
    @property
    def income_after_modeled_charges(self):
        # Not actual available cash: other deductions may themselves require cash payments.
        return self.gross_ordinary_income+self.investment_cash_income-self.total_personal_charges+self.cwb_cash_total


def annual_income(*, employment_income: D, business_net_income: D,
                  other_ordinary_income: D, cpp_coverage: Coverage,
                  self_employed_ei_opt_in: bool,
                  other_net_income_deductions: D = ZERO,
                  taxable_income_deductions: D = ZERO,
                  federal_other_credit_base: D = ZERO,
                  ontario_other_credit_base: D = ZERO,
                  eligible_reduction_dependants: int = 0,
                  employment_pensionable_earnings: D | None = None,
                  employment_insurable_earnings: D | None = None,
                  year: int = 2026, investment_income: InvestmentIncome | None = None,
                  prior_capital_loss_balance: D = ZERO,
                  prior_capital_loss_claim: D = ZERO, retirement: RetirementIncome | None = None, lift_context: LiftContext | None = None, cwb_context: CWBContext | None = None, cpp_projection: CPPProjection | None = None, gains_income: D = ZERO, ordinary_supplement_repayment: bool = False, ordinary_amt: bool = False, amt_history: tuple[AMTVintage,...] = (), foreign_withholding_rate: D | None = None) -> AnnualIncomeResult:
    """Supported ordinary and modeled investment income. Extra deductions/credits must already be eligible.

    Do not pass payroll deductions/credits in extra amounts. No non-capital loss carryforward or general refunds. ordinary_amt opts into ordinary T691/ON428; other_net_income_deductions then assumes only modeled RRSP/FHSA deductions. Explicit foreign_withholding_rate opts into a single-country gross-income proxy and ordinary FTC. LIFT requires explicit ordinary-case context. Retirement amounts must not also be included in other_ordinary_income.
    Investment cash income excludes sale proceeds, capital distributions and ROC;
    use investment ledger cash flow (not this illustrative income property) in projections.
    """
    check(other_ordinary_income,other_net_income_deductions,taxable_income_deductions,
          federal_other_credit_base,ontario_other_credit_base)
    check(gains_income)
    if type(ordinary_supplement_repayment) is not bool: raise ValueError("explicit repayment policy required")
    if cents(gains_income)!=gains_income: raise ValueError('GAINS must be cents')
    if gains_income and (retirement is None or not retirement.gis or not retirement.oas or eligible_reduction_dependants):
        raise ValueError('GAINS integration requires attested ordinary single GIS/OAS recipient')
    p = payroll(employment_income=employment_income,business_net_income=business_net_income,
                cpp_coverage=cpp_coverage,self_employed_ei_opt_in=self_employed_ei_opt_in,
                employment_pensionable_earnings=employment_pensionable_earnings,
                employment_insurable_earnings=employment_insurable_earnings,year=year,cpp_projection=cpp_projection)
    gross = cents(employment_income+business_net_income+other_ordinary_income+(retirement.gross if retirement else ZERO)+gains_income)
    inv = investment_tax(investment_income or InvestmentIncome(), prior_loss_balance=prior_capital_loss_balance, prior_loss_claim=prior_capital_loss_claim, year=year)
    actual = investment_income or InvestmentIncome()
    investment_cash = actual.interest+actual.foreign_income+actual.eligible_dividends+actual.noneligible_dividends
    raw_net = cents(gross+inv.net_income_addition-p.cpp_deduction-other_net_income_deductions)
    before_repayment = max(ZERO,raw_net)
    recovery = ZERO
    gis_deduction = ZERO
    if retirement is not None:
        if retirement.gis and before_repayment > D(retirement_parameters(year)['oas_recovery_threshold']) and not ordinary_supplement_repayment:
            raise NotImplementedError('high-income GIS repayment worksheet requires ordinary-case opt-in')
        # 2025 Federal Worksheet line 23500 and CRA line 25000: in the
        # ordinary no-other-adjustments case, the repayment cap includes GIS.
        recovery = oas_recovery(before_repayment,retirement.oas + (retirement.gis if ordinary_supplement_repayment else ZERO),year)
        gis_deduction = retirement.gis-max(ZERO,recovery-retirement.oas)
    net = max(ZERO,before_repayment-recovery)
    taxable_income_deductions += gis_deduction+gains_income
    fc,oc = retirement_credit_bases(net,retirement,year) if retirement is not None else (ZERO,ZERO)
    if inv.prior_loss_claim > max(ZERO,net-taxable_income_deductions):
        raise ValueError("prior loss claim exceeds remaining taxable income")
    taxable = max(ZERO,cents(net-taxable_income_deductions-inv.prior_loss_claim))
    t = personal_tax(net_income=net,taxable_income=taxable,employment_income=employment_income,
                     federal_extra_credit_base=federal_other_credit_base+p.standard_credit_base+fc,
                     ontario_extra_credit_base=ontario_other_credit_base+p.standard_credit_base+oc,
                     eligible_reduction_dependants=eligible_reduction_dependants,year=year,
                     federal_dividend_credit=inv.federal_dividend_credit, ontario_dividend_credit=inv.ontario_dividend_credit,lift_context=lift_context)
    if type(ordinary_amt) is not bool or (amt_history and not ordinary_amt): raise ValueError('explicit ordinary AMT mode required for carryover')
    if foreign_withholding_rate is not None:
        if not ordinary_amt: raise ValueError('foreign withholding requires ordinary AMT mode')
        check(foreign_withholding_rate)
        if foreign_withholding_rate>D('.15'): raise ValueError('single-country withholding rate must be at most 15%')
    foreign=None; amt=None
    if foreign_withholding_rate is not None:
        foreign=foreign_credits(t,taxable,actual.foreign_income,cents(actual.foreign_income*foreign_withholding_rate),year,eligible_reduction_dependants)
    if ordinary_amt:
        t,amt=settle_amt(t,taxable,actual,inv,p.cpp_deduction,amt_history,year,foreign=foreign,employment=employment_income,net=net,lift_context=lift_context,dependants=eligible_reduction_dependants)
    if foreign:
        # ON428 FTC precedes LIFT. Re-cap the latter after the credit.
        t=replace(t,federal_tax=t.federal_tax-foreign.federal_credit,ontario_foreign_credit=foreign.ontario_credit,lift_credit_applied=min(t.lift_credit_applied,max(ZERO,t.ontario_basic_tax+t.surtax-t.ontario_dividend_credit_applied-t.reduction-foreign.ontario_credit)))
    cwb=ZERO; status='not_assessed'
    if cwb_context is not None:
        if not isinstance(cwb_context,CWBContext): raise ValueError('invalid CWB context')
        if cwb_context.eligible:
            # Schedule 6 Part A excludes pension income from working income;
            # Part B starts from line 23600. The ordinary attested context
            # excludes UCCB/RDSP and exempt-income adjustments.
            if eligible_reduction_dependants or business_net_income < 0:
                raise NotImplementedError('CWB integration restricted to attested ordinary single working cases without business losses')
            cwb=basic_cwb(working_income=max(ZERO,employment_income+business_net_income),adjusted_net_income=net,year=year)
            status='reconstructed_2026' if year==2026 else 'current_law_scenario'
        else: status='ineligible_attested'
    settlement=settle_cwb(cwb,cwb_context.advances_received if cwb_context is not None else ZERO)
    return AnnualIncomeResult(gross,raw_net,net,taxable,p,t,inv,investment_cash,retirement,recovery,before_repayment,cwb,status,gains_income,settlement.advances,settlement.line41500,amt,foreign)
