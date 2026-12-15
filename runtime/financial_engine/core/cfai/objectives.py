"""Phase 5F: deterministic objectives for the restricted ordinary-tax model.
No financial recommendations; metrics are not stochastic probabilities.
"""
from dataclasses import dataclass
from decimal import Decimal as D
from .ledger import cents
from .parameters import ParameterProvider

Z=D('0'); ONE=D('1')

@dataclass(frozen=True)
class AMTScreen:
    year: int
    assessment: str
    exemption: D
    adjusted_income_upper_bound: D
    gross_minimum_tax_upper_bound: D
    ordinary_federal_tax: D
    potential_additional_amt: bool


def screen_amt(tax, year, provider, assessment='annual'):
    """Conservative federal AMT screen for the modeled ordinary income sources.

    T691 (2025) parts 1/5: 100% ordinary capital gains, 50% CPP deduction
    addback, removal of dividend gross-up, restricted prior losses and credits.
    For a deliberately loose upper bound, retain dividend gross-ups, add back
    all CPP deductions and prior capital losses, omit all minimum-tax credits.
    Excludes unmodeled sources, special deductions, historical AMT carryovers.
    A positive flag is not a calculated AMT liability. False positives allowed.
    """
    exemption=D(provider.for_year(year).data('tax')['federal']['thresholds'][3])
    inv=tax.investment
    upper=tax.taxable_income+tax.payroll.cpp_deduction
    if inv is not None:
        upper+=inv.prior_loss_claim+inv.taxable_capital_gain
        # Protect against a cent of inclusion-rate rounding in the bound.
        if inv.taxable_capital_gain: upper+=D('.01')
    gross=cents(max(Z,upper-exemption)*D('.205'))
    return AMTScreen(year,assessment,exemption,upper,gross,tax.tax.federal_tax,gross>tax.tax.federal_tax)


@dataclass(frozen=True)
class LifetimeMetrics:
    terminal_after_tax_real: D | None
    income_tax_nominal: D
    income_tax_pv: D
    terminal_incremental_tax_pv: D | None
    lifetime_income_tax_pv: D | None
    payroll_pv: D
    cwb_cash_pv: D
    terminal_incremental_cwb_pv: D | None
    retirement_years: int
    funded_retirement_years: int
    retirement_required_pv: D
    retirement_funded_pv: D
    retirement_shortfall_pv: D
    retirement_funding_ratio: D | None
    retirement_fully_funded: bool | None
    first_retirement_shortfall_year: int | None
    lifetime_unmet_expenses_pv: D
    working_unmet_expenses_pv: D
    debt_payment_shortfall_pv: D
    terminal_liabilities: D
    terminal_arrears: D
    amt_flags: tuple[AMTScreen,...]
    objective_status: str
    objective_reasons: tuple[str,...]
    minimization_vector: tuple[D,D,D] | None


def lifetime_metrics(request, rows, terminal):
    """Year-end discounting, no per-year rounding before summing PVs.
    Retirement funding ratio measures living expense fulfillment, not a
    survival probability. Debt/arrears/working shortfalls are separately
    reported for feasibility constraints. Only age-95 research evaluations
    with supported terminal valuation and either computed restricted AMT or a clear legacy AMT screen export
    minimization vectors. Diagnostic metrics are retained for rejected cases.
    """
    path=request.economic_path; pp=ParameterProvider(request.financial_parameters)
    tax_nom=tax_pv=payroll=cwb=req=paid=unmet=working_unmet=debt=Z
    years=funded=0; first=None; flags=[]; discount=ONE
    for row in rows:
        a=row.annual; y=row.year; discount*=ONE+path.at(y).discount_rate
        tax_nom+=a.tax.total_income_tax; tax_pv+=a.tax.total_income_tax/discount
        payroll+=a.tax.payroll.total/discount; cwb+=a.tax.cwb_cash_total/discount
        unmet+=a.unmet_expenses/discount; debt+=a.debt_payment_shortfall/discount
        if row.working: working_unmet+=a.unmet_expenses/discount
        else:
            years+=1; funded+=int(a.fully_funded)
            expense_paid=a.essential_paid+a.discretionary_paid
            req+=(expense_paid+a.unmet_expenses)/discount; paid+=expense_paid/discount
            if not a.fully_funded and first is None: first=y
        if a.tax.amt is None:
            screen=screen_amt(a.tax,y,pp)
            if screen.potential_additional_amt: flags.append(screen)
    last=rows[-1]; closing=last.annual.closing
    if years:
        ratio=ONE if req==0 else paid/req
        if not Z<=ratio<=ONE: raise ArithmeticError('invalid retirement funding ratio')
    else: ratio=None
    terminal_tax=terminal_cwb=wealth=lifetime_tax=None
    if terminal is not None:
        terminal_tax=terminal.incremental_income_tax/discount
        terminal_cwb=terminal.incremental_cwb_cash/discount
        lifetime_tax=cents(tax_pv+terminal_tax)
        wealth=path.real_closing(terminal.after_tax_net_worth,last.year)
        if terminal.revised_assessment.amt is None:
            screen=screen_amt(terminal.revised_assessment,last.year,pp,'terminal_revised')
            if screen.potential_additional_amt: flags.append(screen)
    reasons=[]
    if request.purpose!='research': reasons.append('diagnostic_only')
    if request.horizon_age!=95: reasons.append('nonstandard_horizon')
    if terminal is None: reasons.append('terminal_unsupported')
    if not years: reasons.append('no_retirement_period')
    if flags: reasons.append('potential_amt_unmodeled')
    status='ready_restricted' if not reasons else 'not_ready'
    # Preserve unrounded ratio for optimization; money rounded once at output.
    vector=(-wealth,lifetime_tax,-ratio) if not reasons else None
    return LifetimeMetrics(wealth,cents(tax_nom),cents(tax_pv),cents(terminal_tax) if terminal_tax is not None else None,lifetime_tax,
        cents(payroll),cents(cwb),cents(terminal_cwb) if terminal_cwb is not None else None,years,funded,cents(req),cents(paid),cents(req-paid),ratio,
        funded==years if years else None,first,cents(unmet),cents(working_unmet),cents(debt),closing.liabilities,
        closing.tax_arrears+closing.payroll_arrears+closing.business_arrears,tuple(flags),status,tuple(reasons),vector)
