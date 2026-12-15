"""Hypothetical same-year full liquidation; not a death-tax/estate calculator.
Retain annual transactions and recompute ordinary taxes on combined income.
"""
from dataclasses import dataclass, replace
from decimal import Decimal as D
from .annual_state import AnnualResult
from .annual_income import annual_income, AnnualIncomeResult
from .investments import InvestmentIncome, aggregate_income
from .parameters import ParameterProvider, ACTIVE

Z=D('0.00')

class TerminalUnsupported(NotImplementedError):
    """Known missing financial coverage, not insolvency."""

@dataclass(frozen=True)
class TerminalValuation:
    year: int
    scenario: str
    cash: D
    tfsa: D
    rrsp: D
    rrif: D
    fhsa: D
    taxable_proceeds: D
    taxable_acb: D
    additional_realized_gain: D
    liabilities: D
    pre_liquidation_net_worth: D
    base_assessment: AnnualIncomeResult
    revised_assessment: AnnualIncomeResult
    incremental_income_tax: D
    incremental_cwb_cash: D
    after_tax_net_worth: D
    parameter_digest: str
    retained_home_value: D = Z
    @property
    def liquidation_cost(self):
        return self.incremental_income_tax-self.incremental_cwb_cash


def terminal_liquidation(annual: AnnualResult, provider: ParameterProvider, *, loss_sale_confirmed: bool=False) -> TerminalValuation:
    """Use final year's exact assessed inputs, opening loss balance, and same
    parameter snapshot. No second growth/withdrawal/year or payroll charge.
    Only remaining balances are liquidated. No new contributions/deductions,
    sale costs, spousal rollovers, carrybacks or post-horizon benefits. Optional ordinary AMT and withholding policy is replayed with opening-year vintage history, not closing-year credits.
    A taxable loss requires explicit legal eligibility attestation.
    """
    if not isinstance(annual,AnnualResult) or not isinstance(provider,ParameterProvider): raise TypeError('annual result and parameter provider required')
    if type(loss_sale_confirmed) is not bool: raise ValueError('explicit loss eligibility required')
    if ACTIVE.get() is not None: raise RuntimeError('terminal valuation requires its own parameter scope')
    s=annual.closing; r=s.registered; year=r.year-1
    if annual.reconciliation_error or annual.cash_reconciliation_error: raise ArithmeticError('unreconciled annual settlement')
    if s.gis_correction_balance: raise TerminalUnsupported('outstanding GIS correction balance')
    if annual.gis_method.startswith('special_assessment'): raise TerminalUnsupported('special GIS estimates require reassessment before terminal valuation')
    if not annual.tax_inputs: raise TerminalUnsupported('missing exact annual assessment input record')
    if r.rrsp_unused or r.fhsa_unused: raise TerminalUnsupported('unused registered deductions require terminal deduction/refund treatment')
    if s.taxable.value==0 and s.taxable.acb: raise TerminalUnsupported('worthless property disposition requires verified treatment')
    gain=s.taxable.value-s.taxable.acb
    if gain<0 and not loss_sale_confirmed: raise TerminalUnsupported('terminal capital loss requires explicit loss-sale eligibility')
    kwargs=dict(annual.tax_inputs)
    if kwargs['year']!=year or kwargs['retirement'].age_at_year_end!=year-r.birth_year: raise ArithmeticError('terminal assessment chronology mismatch')
    with provider.activate(year) as snapshot:
        if annual.parameter_digest is not None and annual.parameter_digest!=snapshot.digest: raise ValueError('terminal parameter snapshot mismatch')
        base=annual_income(**kwargs)
        if base!=annual.tax: raise ArithmeticError('terminal base assessment does not reproduce settled tax')
        # Ordinary same-year actual disposal. RRIF included in qualifying pension
        # where applicable, RRSP/FHSA as ordinary taxable withdrawals; TFSA free.
        kwargs['other_ordinary_income']+=r.rrsp+r.fhsa
        kwargs['retirement']=replace(kwargs['retirement'],rrif_withdrawals=kwargs['retirement'].rrif_withdrawals+r.rrif)
        kwargs['investment_income']=aggregate_income(kwargs['investment_income'],InvestmentIncome(realized_capital_gain=gain))
        kwargs['prior_capital_loss_claim']=Z
        kwargs['ordinary_supplement_repayment']=True
        try:
            revised=annual_income(**kwargs)
        except NotImplementedError as exc:
            raise TerminalUnsupported(str(exc)) from exc
        # Use opening-year carryforward, not closing loss balance; re-net the
        # entire year's realized gain/loss before applying prior-year claims.
        claim=min(kwargs['prior_capital_loss_balance'],revised.investment.taxable_capital_gain,revised.taxable_income)
        if claim:
            try: revised=annual_income(**{**kwargs,'prior_capital_loss_claim':claim})
            except NotImplementedError as exc: raise TerminalUnsupported(str(exc)) from exc
        if revised.payroll!=base.payroll: raise ArithmeticError('liquidation changed payroll')
        dt=revised.total_income_tax-base.total_income_tax
        db=revised.cwb_cash_total-base.cwb_cash_total
        wealth=s.comprehensive_net_worth-dt+db
        # Independent gross cash less existing obligations and incremental charges.
        if wealth!=s.cash+r.total+s.taxable.value+s.home_value-s.liabilities-dt+db: raise ArithmeticError('terminal wealth bridge failed')
        return TerminalValuation(year,'financial_liquidation_home_retained' if s.home_value else 'same_year_full_liquidation_ordinary_tax',s.cash,r.tfsa,r.rrsp,r.rrif,r.fhsa,s.taxable.value,s.taxable.acb,gain,s.liabilities,s.comprehensive_net_worth,base,revised,dt,db,wealth,snapshot.digest,s.home_value)
