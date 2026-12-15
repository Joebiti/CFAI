"""Annual CAD investment ledger for homogeneous identical-property pools.
No cash creation; prices are EX distributions. Not a trade-level tax lot engine.
"""
from dataclasses import dataclass, fields
from decimal import Decimal as D
from .parameters import load_parameters
from .ledger import cents
from .personal_tax import check

Z = D('0.00')


def money(*xs):
    check(*xs)
    if any(cents(x) != x for x in xs):
        raise ValueError('monetary inputs must be exact cents')


@dataclass(frozen=True)
class Position:
    value: D
    acb: D
    def __post_init__(self):
        money(self.value, self.acb)


@dataclass(frozen=True)
class Distributions:
    interest: D = Z
    eligible_dividends: D = Z
    noneligible_dividends: D = Z
    foreign_income: D = Z
    capital_gain_distributions: D = Z
    return_of_capital: D = Z
    def __post_init__(self):
        money(*(getattr(self, f.name) for f in fields(self)))
    @property
    def total(self):
        return sum((getattr(self, f.name) for f in fields(self)), Z)


@dataclass(frozen=True)
class InvestmentIncome:
    interest: D = Z
    eligible_dividends: D = Z
    noneligible_dividends: D = Z
    foreign_income: D = Z
    realized_capital_gain: D = Z  # signed, eligible capital property only
    def __post_init__(self):
        money(self.interest, self.eligible_dividends, self.noneligible_dividends, self.foreign_income)
        if cents(self.realized_capital_gain) != self.realized_capital_gain:
            raise ValueError('gain must be exact cents')


@dataclass(frozen=True)
class InvestmentStep:
    closing: Position
    income: InvestmentIncome
    price_change: D
    distributions: D
    reinvested: D
    purchase: D
    sale: D
    sale_fee: D
    acb_sold: D
    roc_gain: D
    @property
    def cash_flow(self):
        return self.distributions-self.reinvested-self.purchase+self.sale-self.sale_fee


class UnsupportedLossSale(ValueError):
    """Loss sale requires separate attested superficial-loss treatment."""


def investment_step(opening: Position, *, price_return: D = Z,
                    distributions: Distributions = Distributions(), reinvest: D = Z,
                    purchase: D = Z, sale: D = Z, sale_fee: D = Z,
                    loss_eligible: bool = False) -> InvestmentStep:
    """Order: ex-distribution price growth, distribution/ROC, sale, reinvest/buy.
    Purchase/reinvest are amounts invested, no purchase commission modeled.
    loss_eligible is an explicit external assertion of no loss denial (including
    superficial loss across affiliated accounts and years). No foreign withholding.
    A sale is gross proceeds, and a fee is a separate cash outflow.
    """
    money(reinvest, purchase, sale, sale_fee)
    if not isinstance(price_return,D) or not price_return.is_finite() or price_return < -1:
        raise ValueError('invalid ex-distribution price return')
    if type(loss_eligible) is not bool:
        raise ValueError('loss eligibility must be boolean')
    if not opening.value and distributions.total:
        raise ValueError('distributions require an opening investment value')
    if reinvest > distributions.total or sale_fee > sale:
        raise ValueError('reinvestment or fees exceed funding')
    marked = cents(opening.value*(1+price_return))
    price_change = marked-opening.value
    if sale > marked:
        raise ValueError('sale exceeds marked value')
    roc_gain = max(Z, distributions.return_of_capital-opening.acb)
    basis = max(Z, opening.acb-distributions.return_of_capital)
    acb_sold = cents(basis*sale/marked) if sale else Z
    gain = sale-sale_fee-acb_sold
    if gain < 0 and (not loss_eligible or purchase or reinvest):
        raise UnsupportedLossSale(f'loss sale requires verified eligibility and no same-step purchase/reinvestment; marked={marked}; basis={basis}; sale={sale}; acb_sold={acb_sold}; fee={sale_fee}; loss={-gain}; attested={loss_eligible}')
    closing = Position(marked-sale+purchase+reinvest, basis-acb_sold+purchase+reinvest)
    inc = InvestmentIncome(distributions.interest, distributions.eligible_dividends,
        distributions.noneligible_dividends, distributions.foreign_income,
        gain+roc_gain+distributions.capital_gain_distributions)
    return InvestmentStep(closing,inc,price_change,distributions.total,reinvest,purchase,sale,sale_fee,acb_sold,roc_gain)


def aggregate_income(*entries: InvestmentIncome) -> InvestmentIncome:
    return InvestmentIncome(*(sum((getattr(e,f.name) for e in entries),Z) for f in fields(InvestmentIncome)))


@dataclass(frozen=True)
class InvestmentTax:
    taxable_eligible_dividends: D
    taxable_noneligible_dividends: D
    taxable_capital_gain: D
    net_capital_loss_created: D
    prior_loss_claim: D
    closing_loss_balance: D
    net_income_addition: D
    federal_dividend_credit: D
    ontario_dividend_credit: D


def investment_tax(income: InvestmentIncome, *, prior_loss_balance: D = Z,
                   prior_loss_claim: D = Z, year: int = 2026) -> InvestmentTax:
    """Loss balances/claims in taxable dollars at current inclusion rate (50%).
    Prior loss claim affects taxable income only, not net income. Caller must
    normalize historical loss balances; no carrybacks, special losses or FTCs.
    """
    money(prior_loss_balance, prior_loss_claim)
    p = load_parameters('investment',year)
    e = cents(income.eligible_dividends*D(p['eligible_gross_up']))
    n = cents(income.noneligible_dividends*D(p['noneligible_gross_up']))
    g = cents(max(Z,income.realized_capital_gain)*D(p['capital_gain_inclusion']))
    loss = cents(max(Z,-income.realized_capital_gain)*D(p['capital_gain_inclusion']))
    if prior_loss_claim > min(prior_loss_balance,g):
        raise ValueError('prior capital loss claim exceeds eligible gains or balance')
    f = cents(e*D(p['federal_eligible_credit'])+n*D(p['federal_noneligible_credit']))
    o = cents(e*D(p['ontario_eligible_credit'])+n*D(p['ontario_noneligible_credit']))
    return InvestmentTax(e,n,g,loss,prior_loss_claim,prior_loss_balance+loss-prior_loss_claim,
                         income.interest+income.foreign_income+e+n+g,f,o)
