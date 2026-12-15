"""Standalone annual, non-redeemable, fixed-rate GIC contract.
Annual interest paid in cash; principal paid at maturity. No auto-renewal,
no early redemption, no assumed lender quote or deposit insurance coverage.
Not yet wired into household investment allocator.
"""
from dataclasses import dataclass
from decimal import Decimal as D
from cfai.registered import money,Z
from cfai.ledger import cents

@dataclass(frozen=True)
class GIC:
    principal:D
    annual_rate:D
    purchase_year:int
    term_years:int
    def __post_init__(self):
        if not money(self.principal):raise ValueError('positive principal required')
        if not isinstance(self.annual_rate,D) or not self.annual_rate.is_finite() or not Z<=self.annual_rate<=1:raise ValueError('explicit finite annual rate required')
        if type(self.purchase_year) is not int or not 1900<=self.purchase_year<=2199 or type(self.term_years) is not int or self.term_years not in (1,3,5):raise ValueError('unsupported term or purchase year')
    @property
    def maturity_year(self):return self.purchase_year+self.term_years
    def payment(self,year):
        if type(year) is not int or year<self.purchase_year:raise ValueError('invalid settlement year')
        active=self.purchase_year<year<=self.maturity_year
        interest=cents(self.principal*self.annual_rate) if active else Z
        returned=self.principal if year==self.maturity_year else Z
        return dict(interest=interest,principal_returned=returned,locked_principal=self.principal if year<self.maturity_year else Z,available_cash=interest+returned)
