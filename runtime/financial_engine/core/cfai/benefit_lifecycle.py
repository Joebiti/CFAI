"""Opt-in ordinary benefit lifecycle policies, not an administrative approval engine.
GAINS uses ordinary historical GIS assessable income (Ontario Act s.1); special
provincial estimates and partial/deferred OAS require separate implementation.
CWB advances are valid external receipts, never inferred from candidate income.
"""
from dataclasses import dataclass
from decimal import Decimal as D
from .ledger import cents
from .personal_tax import check
from .gains_tables import monthly_gains_2026
from .gis_tables import GISPaymentMonth
from .retirement import month_id
from .worker_benefit import CWBContext
Z=D(0)

@dataclass(frozen=True)
class CWBPolicy:
    ordinary_conditions_confirmed: bool
    # All unlisted years assume zero advances. Supplied advances must be valid
    # basic ACWB actually received or explicitly scenario-attested, not arbitrary grants.
    advances_by_year: tuple[tuple[int,D],...] = ()
    def __post_init__(self):
        if self.ordinary_conditions_confirmed is not True: raise ValueError('confirm ordinary single CWB eligibility conditions, including residency and student restrictions')
        if type(self.advances_by_year) is not tuple: raise ValueError('immutable ACWB schedule required')
        seen=set()
        for entry in self.advances_by_year:
            if type(entry) is not tuple or len(entry)!=2: raise ValueError('year/amount pair required')
            y,v=entry
            if type(y) is not int or y<2026 or y in seen: raise ValueError('invalid or duplicate ACWB year')
            check(v)
            if cents(v)!=v: raise ValueError('ACWB must be cents')
            seen.add(y)
    def context(self,year,age,employment,business):
        if business<0: raise NotImplementedError('CWB business losses require separate working-income calculation')
        return CWBContext(age>=19 and employment+business>0,dict(self.advances_by_year).get(year,Z))

@dataclass(frozen=True)
class GainsPolicy:
    ordinary_ontario_eligibility_confirmed: bool
    future_policy: str='reject' # or explicit frozen nominal scenario
    def __post_init__(self):
        if self.ordinary_ontario_eligibility_confirmed is not True: raise ValueError('confirm Ontario GAINS residency and eligibility conditions')
        if self.future_policy not in ('reject','frozen_q4'): raise ValueError('unknown future GAINS policy')

@dataclass(frozen=True)
class GainsPaymentMonth:
    year: int
    month: int
    base_income_year: int
    assessment_income: D
    age_group: str
    payment: D
    table_status: str


def gains_for_gis_months(*,year,birth_year,birth_month,gis_months:tuple[GISPaymentMonth,...],policy:GainsPolicy):
    """Use ordinary prior-income GIS records as assessment inputs for single
    full nondeferred OAS recipients. The Ontario Act separately governs special
    estimates, which are not mapped here. Future Q4 freeze is a scenario only.
    """
    if not isinstance(policy,GainsPolicy): raise ValueError('explicit GAINS policy required')
    if type(gis_months) is not tuple: raise ValueError('immutable GIS record sequence required')
    if not gis_months: return Z,'ineligible',()
    if year<2026 or (year>2026 and policy.future_policy=='reject'): raise NotImplementedError('unpublished GAINS tables require explicit scenario')
    seen=set(); rows=[]
    for g in gis_months:
        if not isinstance(g,GISPaymentMonth) or g.year!=year or g.month not in range(1,13) or g.month in seen: raise ValueError('invalid or duplicate GIS month')
        if g.assessment_rule!='ordinary': raise NotImplementedError('GAINS special assessments require provincial rules')
        if g.base_income_year!=year-(2 if g.month<=6 else 1): raise ValueError('GAINS assessment year mismatch')
        check(g.assessment_income,g.payment)
        if cents(g.assessment_income)!=g.assessment_income or cents(g.payment)!=g.payment: raise ValueError('GAINS requires exact-cent assessment and GIS payment')
        if month_id(year,g.month)<month_id(birth_year,birth_month)+65*12+1: raise ValueError('GAINS before ordinary pension commencement')
        if g.table_status!=('published_2026' if year==2026 else 'projected_q4_indexed'): raise ValueError('unexpected GIS table provenance')
        seen.add(g.month)
        age='75+' if month_id(year,g.month)>=month_id(birth_year,birth_month)+75*12+1 else '65-74'
        q=(g.month-1)//3+1 if year==2026 else 4
        payment=monthly_gains_2026(quarter=q,age_group=age,category='single',private_income=g.assessment_income,eligible=g.payment>0)
        status='published_2026' if year==2026 else 'projected_frozen_q4'
        rows.append(GainsPaymentMonth(year,g.month,g.base_income_year,g.assessment_income,age,payment,status))
    return sum((g.payment for g in rows),Z),status,tuple(rows)
