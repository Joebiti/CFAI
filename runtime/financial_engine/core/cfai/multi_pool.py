"""Phase 7B.2B: isolated CAD accounting for two distinct synthetic instruments.
Cash stays external; no statutory loss eligibility or lifetime integration yet.
"""
from dataclasses import dataclass
from decimal import Decimal as D, Context, ROUND_HALF_EVEN, localcontext
from typing import Literal
from .investments import (Z, Position, Distributions, InvestmentIncome,
                          InvestmentStep, UnsupportedLossSale, aggregate_income,
                          investment_step, money)
from .ledger import cents

Instrument = Literal['synthetic_equity', 'synthetic_fixed_income']
_ACCOUNTING_CONTEXT = Context(prec=28, rounding=ROUND_HALF_EVEN)

class UnsupportedPoolLossSale(UnsupportedLossSale):
    """Unverified disposition loss before netting across instruments."""
    def __init__(self, instrument: Instrument, detail: str):
        self.instrument = instrument
        super().__init__(f'{instrument}: {detail}')

class UnsupportedZeroValuePool(ValueError):
    """Exhausted position cannot be acquired into without quantity history."""

class InsufficientPortfolioCash(ValueError):
    """Explicit available cash cannot fund net portfolio transactions."""

@dataclass(frozen=True)
class SyntheticTaxablePortfolio:
    """One taxpayer; fixed slots denote distinct fictional identical-property
    pools, not arbitrary collections of real securities. No ACB transfers.
    """
    equity: Position
    fixed_income: Position
    equity_unpriced: bool = False
    fixed_income_unpriced: bool = False

    def __post_init__(self):
        if type(self.equity) is not Position or type(self.fixed_income) is not Position:
            raise ValueError('explicit Position required for each instrument')
        for slot in ('equity', 'fixed_income'):
            position = getattr(self, slot)
            flag = slot + '_unpriced'
            if type(getattr(self, flag)) is not bool or (getattr(self, flag) and position.value):
                raise ValueError('invalid unpriced instrument flag')
            if not position.value and position.acb:
                object.__setattr__(self, flag, True)

    @property
    def market_value(self):
        with localcontext(_ACCOUNTING_CONTEXT):
            return self.equity.value + self.fixed_income.value

    @property
    def total_acb(self):
        """Reporting total only, not a disposition cost base."""
        with localcontext(_ACCOUNTING_CONTEXT):
            return self.equity.acb + self.fixed_income.acb

    @property
    def stranded_acb(self):
        with localcontext(_ACCOUNTING_CONTEXT):
            return sum((p.acb for p in (self.equity, self.fixed_income) if not p.value), Z)

    @classmethod
    def from_synthetic_aggregate(cls, opening: Position, *, equity_value: D, equity_acb: D):
        """Explicit scenario split, never infer real-security allocations.
        Fixed income receives the exact residual of both supplied amounts.
        """
        if type(opening) is not Position:
            raise ValueError('explicit aggregate Position required')
        with localcontext(_ACCOUNTING_CONTEXT):
            money(equity_value, equity_acb)
            if equity_value > opening.value or equity_acb > opening.acb:
                raise ValueError('opening allocation exceeds aggregate')
            result = cls(Position(equity_value, equity_acb),
                         Position(opening.value-equity_value, opening.acb-equity_acb))
            if result.stranded_acb:
                raise UnsupportedZeroValuePool('opening split cannot assign basis to zero-value instrument')
            return result

@dataclass(frozen=True)
class PoolAction:
    """One ex-distribution mark, distribution, sale, and acquisition step.
    No purchase commissions, FX or free-form loss eligibility assertion.
    """
    price_return: D = Z
    distributions: Distributions = Distributions()
    reinvest: D = Z
    purchase: D = Z
    sale: D = Z
    sale_fee: D = Z

    def __post_init__(self):
        money(self.reinvest, self.purchase, self.sale, self.sale_fee)
        if type(self.distributions) is not Distributions:
            raise ValueError('explicit Distributions required')
        if (not isinstance(self.price_return, D) or not self.price_return.is_finite()
                or self.price_return < -1):
            raise ValueError('invalid ex-distribution price return')
        if self.reinvest > self.distributions.total or self.sale_fee > self.sale:
            raise ValueError('reinvestment or fees exceed funding')

@dataclass(frozen=True)
class PoolResult:
    instrument: Instrument
    opening: Position
    action: PoolAction
    step: InvestmentStep
    unpriced: bool

    @property
    def disposition_gain(self):
        with localcontext(_ACCOUNTING_CONTEXT):
            return self.step.sale-self.step.sale_fee-self.step.acb_sold

@dataclass(frozen=True)
class PortfolioStep:
    opening_cash: D
    equity: PoolResult
    fixed_income: PoolResult

    @property
    def closing(self):
        return SyntheticTaxablePortfolio(self.equity.step.closing, self.fixed_income.step.closing,
                                             self.equity.unpriced, self.fixed_income.unpriced)

    @property
    def income(self) -> InvestmentIncome:
        with localcontext(_ACCOUNTING_CONTEXT):
            return aggregate_income(self.equity.step.income, self.fixed_income.step.income)

    @property
    def cash_flow(self):
        with localcontext(_ACCOUNTING_CONTEXT):
            return self.equity.step.cash_flow+self.fixed_income.step.cash_flow

    @property
    def closing_cash(self):
        with localcontext(_ACCOUNTING_CONTEXT):
            return self.opening_cash+self.cash_flow

    @property
    def price_change(self):
        with localcontext(_ACCOUNTING_CONTEXT):
            return self.equity.step.price_change+self.fixed_income.step.price_change

    @property
    def distributions(self):
        with localcontext(_ACCOUNTING_CONTEXT):
            return self.equity.step.distributions+self.fixed_income.step.distributions

    @property
    def sale_fees(self):
        with localcontext(_ACCOUNTING_CONTEXT):
            return self.equity.step.sale_fee+self.fixed_income.step.sale_fee


def _pool_step(instrument: Instrument, opening: Position, action: PoolAction, unpriced: bool, *, loss_eligible: bool = False):
    if type(action) is not PoolAction:
        raise ValueError('explicit PoolAction required')
    marked = cents(opening.value*(1+action.price_return))
    unpriced = unpriced or bool(not marked and (opening.value or opening.acb))
    if unpriced and (action.purchase or action.reinvest):
        raise UnsupportedZeroValuePool(f'{instrument}: acquisition into exhausted instrument requires quantity/price history')
    try:
        step = investment_step(opening, price_return=action.price_return,
                               distributions=action.distributions, reinvest=action.reinvest,
                               purchase=action.purchase, sale=action.sale, sale_fee=action.sale_fee,
                               loss_eligible=loss_eligible)
    except UnsupportedLossSale as exc:
        raise UnsupportedPoolLossSale(instrument, str(exc)) from exc
    return PoolResult(instrument, opening, action, step, unpriced)


def step_taxable_portfolio(opening: SyntheticTaxablePortfolio, *, opening_cash: D,
                           equity: PoolAction = PoolAction(),
                           fixed_income: PoolAction = PoolAction()) -> PortfolioStep:
    """Atomic immutable trial; aggregate cash/income only after both succeed.
    Either sale can fund either purchase. Cash must be nonnegative at end;
    this is not a dated liquidity or annual tax settlement. Caller must not
    post both closing cash and flows a second time. Losses fail closed.
    """
    return _step_taxable_portfolio(opening, opening_cash=opening_cash, equity=equity,
                                   fixed_income=fixed_income, eligible=frozenset())


def _step_taxable_portfolio(opening, *, opening_cash, equity, fixed_income, eligible):
    """Internal primitive; restricted dated-plan module supplies eligibility.
    The original public step always supplies an empty eligibility set.
    """
    if type(opening) is not SyntheticTaxablePortfolio:
        raise ValueError('explicit synthetic portfolio required')
    with localcontext(_ACCOUNTING_CONTEXT):
        money(opening_cash)
        result = PortfolioStep(opening_cash,
                               _pool_step('synthetic_equity', opening.equity, equity, opening.equity_unpriced,
                                          loss_eligible='synthetic_equity' in eligible),
                               _pool_step('synthetic_fixed_income', opening.fixed_income, fixed_income, opening.fixed_income_unpriced,
                                          loss_eligible='synthetic_fixed_income' in eligible))
        if result.closing_cash < 0:
            raise InsufficientPortfolioCash('net portfolio acquisitions exceed available cash')
        return result
