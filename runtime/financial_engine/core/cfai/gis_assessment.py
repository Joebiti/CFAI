"""Restricted section 14 estimated-income statements, not automatic eligibility.
Payment periods start July 1. Inputs are already adjusted under OAS Act s.2.
No claim filing, adjudication, retrospective adjustments or partial-OAS calculation.
"""
from dataclasses import dataclass
from decimal import Decimal as D
from .ledger import cents
from .personal_tax import check
from .retirement import month_id, gis_earnings_exemption
Z=D(0)


def payment_period(year, month):
    month_id(year,month)
    return year if month>=7 else year-1


@dataclass(frozen=True)
class SpecialGISAssessment:
    period_start_year: int
    event_year: int
    event_month: int
    event: str # cessation | pension_reduction
    pension_income_segment: D # sum in statutory segment, NOT annualized
    continuing_adjusted_earnings: D # excludes ceased source; s.2 adjusted
    historical_other_income: D # base calendar year, as though no earnings/pensions
    accepted_statement_confirmed: bool

    def __post_init__(self):
        if type(self.period_start_year) is not int or self.period_start_year<2020:
            raise ValueError('invalid payment period')
        month_id(self.event_year,self.event_month)
        if self.event not in ('cessation','pension_reduction'):
            raise ValueError('unsupported event')
        if self.accepted_statement_confirmed is not True:
            raise ValueError('explicit accepted-statement scenario required')
        check(self.pension_income_segment,self.continuing_adjusted_earnings,self.historical_other_income)
        if any(cents(v)!=v for v in (self.pension_income_segment,self.continuing_adjusted_earnings,self.historical_other_income)):
            raise ValueError('use cent-denominated income components')
        self._rule()

    def _rule(self):
        y=self.period_start_year; e=self.event_year; m=self.event_month
        period=payment_period(e,m)
        if period==y:
            if self.event=='cessation':
                return ('14(3)',e+1,12) if m==12 else ('14(2)',e,12-m)
            return ('14(4)',e,13-m)
        if period<y:
            if e==y-1:
                return ('14(5)(a)' if self.event=='cessation' else '14(6)(a)',y,12)
            if e==y and m<=6:
                return ('14(5)(b)' if self.event=='cessation' else '14(6)(b)',y,12-m if self.event=='cessation' else 13-m)
        raise ValueError('event outside supported statutory payment-period window')

    @property
    def subsection(self): return self._rule()[0]
    @property
    def estimate_year(self): return self._rule()[1]
    @property
    def base_income_year(self): return self.period_start_year-1
    @property
    def pension_months(self): return self._rule()[2]
    @property
    def assessed_income(self):
        return cents(self.pension_income_segment*12/self.pension_months+self.continuing_adjusted_earnings+self.historical_other_income)

    def applies(self,year,month):
        if payment_period(year,month)!=self.period_start_year: return False
        first=month_id(self.event_year,self.event_month)+(self.event=='cessation')
        return month_id(year,month)>=first


def ordinary_income(*,raw_tax_net_income:D,excluded_benefits:D,employment:D,business:D,
                    employee_cpp:D,self_cpp:D,employee_ei:D,self_ei:D,already_deducted_cpp:D,
                    dividend_credit:D,federal_tax_before_dividend:D):
    """OAS Act s.2 adjustments for ordinary modeled Ontario income only.
    Pre-recovery, pre-floor ITA net income; no unrelated special deductions.
    """
    check(excluded_benefits,employment,employee_cpp,self_cpp,employee_ei,self_ei,already_deducted_cpp,dividend_credit,federal_tax_before_dividend)
    for v in (raw_tax_net_income,business):
        if not isinstance(v,D) or not v.is_finite(): raise ValueError('finite Decimal income required')
    if already_deducted_cpp>employee_cpp+self_cpp: raise ValueError('deducted CPP exceeds paid CPP')
    if employee_cpp+employee_ei>employment or self_cpp+self_ei>max(Z,business): raise ValueError('contribution exceeds earnings')
    eligible=max(Z,employment-employee_cpp-employee_ei)+max(Z,business-self_cpp-self_ei)
    payroll_remaining=employee_cpp+self_cpp+employee_ei+self_ei-already_deducted_cpp
    dividend_adjustment=3*max(Z,dividend_credit-federal_tax_before_dividend)
    return cents(max(Z,raw_tax_net_income-excluded_benefits-payroll_remaining-gis_earnings_exemption(eligible)-dividend_adjustment))
