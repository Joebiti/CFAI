"""Restricted same-year living liquidation of annual synthetic holdings.
No death, carryback, partial superficial loss, or automatic worthlessness.
"""
from datetime import date
from decimal import Decimal as D, localcontext
from .multi_pool_annual import ANNUAL_POLICY, AnnualMultiPoolResult, _aggregate
from .multi_pool import PoolAction, _ACCOUNTING_CONTEXT
from .restricted_losses import SyntheticLossPlan, DatedPoolAction, POLICY, evaluate_restricted_plan
from .terminal import terminal_liquidation, TerminalUnsupported, TerminalValuation
from .investments import Position, Z
from .parameters import ParameterProvider


def terminal_multi_pool(entry: AnnualMultiPoolResult, provider: ParameterProvider) -> TerminalValuation:
    """Validate each loss before netting, then reuse ordinary annual tax replay.
    Annual purchases are already in ACB; they must not be posted a second time.
    An acquisition on the final Dec 31 blocks a loss of that instrument under
    the conservative policy, even if a full sale might satisfy actual law.
    No subsequent acquisitions through Jan 30 are stipulated by the fictional
    policy. This is not legal attestation for real holdings.
    """
    if type(entry) is not AnnualMultiPoolResult or entry.assumption != ANNUAL_POLICY:
        raise ValueError('committed synthetic annual result required')
    with localcontext(_ACCOUNTING_CONTEXT):
        annual=entry.annual; p=entry.closing; year=annual.closing.registered.year-1
        if entry.settlement_date!=date(year,12,31):
            raise ArithmeticError('terminal date mismatch')
        if (_aggregate(entry.portfolio)!=annual.investment_result or
            annual.closing.taxable!=Position(p.market_value,p.total_acb)):
            raise ArithmeticError('terminal portfolio does not match committed annual postings')
        if p.equity_unpriced or p.fixed_income_unpriced:
            raise TerminalUnsupported('unpriced synthetic instrument requires verified disposition treatment')
        for result,holding in ((entry.portfolio.equity,p.equity),(entry.portfolio.fixed_income,p.fixed_income)):
            if holding.value<holding.acb and (result.step.purchase or result.step.reinvested):
                raise TerminalUnsupported(f'{result.instrument}: same-day acquisition conflicts with restricted terminal loss policy')
        plan=SyntheticLossPlan(date(year,12,1),date(year+1,1,30),
               (DatedPoolAction(entry.settlement_date,PoolAction(sale=p.equity.value),PoolAction(sale=p.fixed_income.value)),),(),POLICY)
        sale=evaluate_restricted_plan(p,opening_cash=Z,plan=plan).steps[0].portfolio
        gain=sale.income.realized_capital_gain
        if sale.closing.market_value or sale.closing.total_acb or sale.cash_flow!=p.market_value or gain!=p.market_value-p.total_acb:
            raise ArithmeticError('terminal per-pool liquidation bridge failed')
        # The boolean is internal, not supplied by the strategy or request;
        # per-instrument loss gates have been satisfied above.
        t=terminal_liquidation(annual,provider,loss_sale_confirmed=True)
        if t.additional_realized_gain!=gain:
            raise ArithmeticError('terminal aggregate gain differs from validated sales')
        return t
