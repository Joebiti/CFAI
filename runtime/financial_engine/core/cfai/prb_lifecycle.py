"""Restricted PRB cohorts and a prospective January-only employee election.

No inferred pre-base-year accruals, commencement midyear, mixed/QPP earnings,
partial-year post-retirement accrual, or election revocation. Pension payments
are annual entitlement estimates, not actual Service Canada payment dates.
"""
from dataclasses import dataclass
from datetime import date
from decimal import Decimal as D
from .ledger import cents
from .prb import PRBAccrual, full_year_prb, YMPE, YAMPE
from .retirement import month_id

Z=D(0)

@dataclass(frozen=True)
class PRBLifecyclePolicy:
    birth_day: int
    stop_effective_year: int | None = None
    prior_cpp_anchor_complete: bool = False
    prior_cpp_contributions_active: bool = False
    def __post_init__(self):
        if type(self.birth_day) is not int or not 1<=self.birth_day<=31:
            raise ValueError('explicit birth day required for January age')
        if self.stop_effective_year is not None and (type(self.stop_effective_year) is not int or self.stop_effective_year<2027):
            raise ValueError('prospective January election from 2027 required')
        if type(self.prior_cpp_anchor_complete) is not bool or type(self.prior_cpp_contributions_active) is not bool:
            raise ValueError('explicit existing CPP/PRB history flag required')

    def validate(self,p,strategy,cpp_start):
        date(p.birth_year,p.birth_month,self.birth_day)
        if p.status=='retired' or not (p.employment_income>0 or p.business_net_income>0):
            raise NotImplementedError('PRB policy requires working single-source client')
        if p.employment_income and p.business_net_income or p.business_net_income<0:
            raise NotImplementedError('mixed-source or business loss PRB pending')
        if p.cpp.receiving:
            if not self.prior_cpp_anchor_complete:
                raise ValueError('observed CPP must include existing PRBs and any January 2026 accrual; confirm history')
            if not self.prior_cpp_contributions_active:
                raise NotImplementedError('existing recipients require confirmed active CPP contributions, no prior election')
        elif cpp_start[1]!=1 and cpp_start[0]<p.birth_year+strategy.retirement_age:
            raise NotImplementedError('midyear CPP commencement while working requires statutory earnings allocation')
        if (p.cpp.monthly_amount if p.cpp.receiving else p.cpp_monthly_at_65)<=0:
            raise ValueError('positive CPP entitlement required')
        if strategy.retirement_age>70 and self.stop_effective_year is None:
            raise NotImplementedError("working through the age-70 birthday year requires partial PRB eligibility")
        if self.stop_effective_year is not None:
            y=self.stop_effective_year
            if not p.employment_income or p.business_net_income:
                raise NotImplementedError('self-employment election chronology pending')
            # December of preceding year: receiving CPP, age 65–69, employed.
            a=y-1-p.birth_year
            if not 65<=a<70 or (y-1,12)<cpp_start or y>=p.birth_year+strategy.retirement_age:
                raise ValueError('January stop requires eligible working recipient in preceding December and continued work')

    def stopped(self,year):
        return self.stop_effective_year is not None and year>=self.stop_effective_year


def january_age_months(birth_year,birth_month,birth_day,year):
    date(birth_year,birth_month,birth_day); date(year,1,1)
    return (year-birth_year)*12+1-birth_month-int(birth_day>1)


def accrue(*,year,earnings,profile,policy,provider):
    """Only full calendar contribution years before age-70 birthday year."""
    if year-profile.birth_year>=70:
        raise NotImplementedError('age-70 PRB eligibility period differs from contribution months')
    ympes={y:D(provider.for_year(y).data('payroll')['cpp']['ympe'])
           for y in range(year-3,year+2) if y not in YMPE}
    yampe=None if year in YAMPE else D(provider.for_year(year).data('payroll')['cpp']['yampe'])
    return full_year_prb(contribution_year=year,pensionable_earnings=earnings,
        payment_age_months=january_age_months(profile.birth_year,profile.birth_month,policy.birth_day,year+1),
        receiving_cpp_all_year=True,full_contribution_year=True,ordinary_single_source_confirmed=True,
        ympe_by_year=ympes,prior_yampe=yampe)


def cohort_payment(cohorts: tuple[PRBAccrual,...],year:int,annual_index:D)->D:
    """Each award is already nominal in its first payable year; no double indexation."""
    if not isinstance(annual_index,D) or not annual_index.is_finite() or annual_index<0:
        raise ValueError('explicit nonnegative PRB indexation assumption required')
    if len({c.contribution_year for c in cohorts})!=len(cohorts):
        raise ValueError('duplicate PRB accrual year')
    return sum((12*cents(c.monthly*(1+annual_index)**(year-c.payment_year))
                for c in cohorts if c.payment_year<=year),Z)
