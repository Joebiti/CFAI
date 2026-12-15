"""Restricted Canadian fixed-rate monthly mortgage, nominal semiannual rate.
Monthly cent settlement; explicit renewal scenario, no new lending or foreclosure.
"""
from dataclasses import dataclass, replace
from decimal import Decimal as D, localcontext
from .ledger import cents
Z=D(0)

@dataclass(frozen=True)
class MortgageTerms:
    monthly_payment: D
    amortization_months: int
    term_months: int
    renewal_rate: D
    renewal_term_months: int
    annual_extra_limit: D=Z
    def __post_init__(self):
        for x in (self.monthly_payment,self.annual_extra_limit):
            if cents(x)!=x or x<0: raise ValueError('invalid mortgage money')
        if not self.renewal_rate.is_finite() or not Z<=self.renewal_rate<=1: raise ValueError('invalid renewal rate')
        for x in (self.amortization_months,self.term_months,self.renewal_term_months):
            if type(x) is not int or not 0<=x<=600: raise ValueError('invalid mortgage months')
        if not self.renewal_term_months: raise ValueError('positive renewal term required')

@dataclass(frozen=True)
class MortgageMonth:
    month: int
    opening: D
    rate: D
    interest: D
    due: D
    paid: D
    closing: D
    renewed: bool
    contractual_payment: D

@dataclass(frozen=True)
class MortgageYear:
    closing: D
    annual_rate: D
    terms: MortgageTerms
    months: tuple[MortgageMonth,...]
    @property
    def interest(self): return sum((m.interest for m in self.months),Z)
    @property
    def due(self): return sum((m.due for m in self.months),Z)
    @property
    def payment(self): return sum((m.paid for m in self.months),Z)


def monthly_rate(annual_rate: D) -> D:
    if not isinstance(annual_rate,D) or not annual_rate.is_finite() or not Z<=annual_rate<=1: raise ValueError('invalid mortgage rate')
    with localcontext() as c:
        c.prec=45
        return (1+annual_rate/2)**(D(1)/6)-1


def monthly_payment(balance: D, annual_rate: D, months: int) -> D:
    if cents(balance)!=balance or balance<0 or type(months) is not int or not 1<=months<=600: raise ValueError('invalid amortization inputs')
    with localcontext() as c:
        c.prec=45
        i=monthly_rate(annual_rate)
        return cents(balance/months if not i else balance*i/(1-(1+i)**(-months)))


def mortgage_year(balance: D, annual_rate: D, terms: MortgageTerms, available: D|None=None) -> MortgageYear:
    """None means fully funded reference schedule. Annual budget is assumed
    available from January; actual unpaid interest capitalizes in diagnostic
    default paths (not lender remedies). Final maturity balance becomes due.
    """
    if cents(balance)!=balance or balance<0: raise ValueError('invalid principal')
    if available is not None and (cents(available)!=available or available<0): raise ValueError('invalid available cash')
    monthly_rate(annual_rate)
    rows=[]; t=terms; b=balance; rate=annual_rate; balloon_called=False
    for month in range(1,13):
        if not b: break
        renewed=t.term_months==0 and t.amortization_months>0
        if renewed:
            rate=t.renewal_rate
            t=replace(t,monthly_payment=monthly_payment(b,rate,t.amortization_months),term_months=t.renewal_term_months)
        interest=cents(b*monthly_rate(rate)); total=b+interest
        # Count a maturity balloon once per year, not repeatedly as missed
        # principal in every later month. After that, accrue unpaid interest.
        if t.amortization_months<=1:
            due=interest if balloon_called else total
            balloon_called=True
        else: due=min(total,t.monthly_payment)
        paid=due if available is None else min(available,due)
        if available is not None: available-=paid
        rows.append(MortgageMonth(month,b,rate,interest,due,paid,total-paid,renewed,t.monthly_payment))
        b=total-paid
        t=replace(t,amortization_months=max(0,t.amortization_months-1),term_months=max(0,t.term_months-1))
    return MortgageYear(b,rate,t,tuple(rows))
