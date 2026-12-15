"""Release B hypothetical valuation: exact original method except elective
carryforward claim deferred when historical AMT basis is unavailable.
No actual disposition or tax-return claim is implied.
"""
from dataclasses import replace
from decimal import Decimal as D
from cfai.annual_state import AnnualResult
from .tax_b import annual_income_b as annual_income
from cfai.investments import InvestmentIncome, aggregate_income
from cfai.ledger import cents
from cfai.parameters import ParameterProvider, ACTIVE
from cfai.terminal import TerminalValuation, TerminalUnsupported
Z=D('0.00')
def terminal_value(annual: AnnualResult, provider: ParameterProvider, *, loss_sale_confirmed: bool=False, rental_value=Z, rental_acb=Z, rental_sale_cost=Z) -> TerminalValuation:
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
        property_gain=max(Z,rental_value-rental_sale_cost-rental_acb)
        kwargs['investment_income']=aggregate_income(kwargs['investment_income'],InvestmentIncome(realized_capital_gain=gain+property_gain))
        kwargs['prior_capital_loss_claim']=Z
        if rental_value or rental_acb:kwargs['rental_disposition_taxable_gain']=cents(property_gain*D('.5'))
        kwargs['ordinary_supplement_repayment']=True
        try:
            revised=annual_income(**kwargs)
        except NotImplementedError as exc:
            raise TerminalUnsupported(str(exc)) from exc
        # Use opening-year carryforward, not closing loss balance; re-net the
        # entire year's realized gain/loss before applying prior-year claims.
        claim=min(kwargs['prior_capital_loss_balance'],revised.investment.taxable_capital_gain,revised.taxable_income)
        deferred=Z
        if claim:
            try: revised=annual_income(**{**kwargs,'prior_capital_loss_claim':claim})
            except NotImplementedError as exc:
                if str(exc)!='AMT historical capital-loss basis required above exemption':raise TerminalUnsupported(str(exc)) from exc
                # Elect not to claim this carryforward in the hypothetical valuation.
                # Retain the actual ledger and report the excluded elective deduction.
                deferred=claim
        if revised.payroll!=base.payroll: raise ArithmeticError('liquidation changed payroll')
        dt=revised.total_income_tax-base.total_income_tax
        db=revised.cwb_cash_total-base.cwb_cash_total
        wealth=s.comprehensive_net_worth+rental_value-rental_sale_cost-dt+db
        # Independent gross cash less existing obligations and incremental charges.
        if wealth!=s.cash+r.total+s.taxable.value+s.home_value-s.liabilities+rental_value-rental_sale_cost-dt+db: raise ArithmeticError('terminal wealth bridge failed')
        return TerminalValuation(year,'financial_and_rental_liquidation_proxy_home_retained' if rental_value or rental_acb else ('financial_liquidation_home_retained' if s.home_value else 'same_year_full_liquidation_ordinary_tax'),s.cash,r.tfsa,r.rrsp,r.rrif,r.fhsa,s.taxable.value,s.taxable.acb,gain+property_gain,s.liabilities,s.comprehensive_net_worth+rental_value,base,revised,dt,db,wealth,snapshot.digest,s.home_value),deferred
