"""Versioned intake contract; no statutory eligibility calculations."""
from typing import Literal
from decimal import Decimal
from pydantic import Field, model_validator
from .models import Profile, Accounts, Strict, Money, Rate

class IntakeAccounts(Accounts):
    tfsa_withdrawals_previous_year: Money | None = None
    fhsa_open_year: int | None = Field(None, ge=2023, le=2026)
    fhsa_lifetime_contributions: Money | None = None # cash only, before base year
    fhsa_lifetime_rrsp_transfers: Money | None = None
    fhsa_unused_deductions: Money | None = None
    fhsa_closed: bool | None = None
    fhsa_contributions_blocked: bool | None = None
    fhsa_history_confirmed: bool | None = None # no qualifying withdrawals, excess, designated amounts or special history
    rrsp_excess_contributions: Money | None = None
    rrif_open_year: int | None = Field(None, ge=1950, le=2026)
    rrif_elected_spouse_birth_year: int | None = Field(None, ge=1900, le=2008)
    taxable_interest_share: Rate | None = None
    taxable_eligible_dividend_share: Rate | None = None
    taxable_foreign_income_share: Rate | None = None
    @model_validator(mode='after')
    def composition(self):
        if sum(x or 0 for x in (self.taxable_interest_share,self.taxable_eligible_dividend_share,self.taxable_foreign_income_share)) > 1:
            raise ValueError('taxable return shares exceed one')
        return self

class Benefit(Strict):
    receiving: bool
    monthly_amount: Money | None = None
    start_year: int | None = Field(None, ge=1950, le=2026)
    start_month: int | None = Field(None, ge=1, le=12)
    @model_validator(mode='after')
    def consistency(self):
        if not self.receiving and any(x is not None for x in (self.monthly_amount,self.start_year,self.start_month)):
            raise ValueError('inactive benefit cannot have current payment or start date')
        if (self.start_year is None) != (self.start_month is None):
            raise ValueError('start year and month must be supplied together')
        return self

class IntakeProfile(Profile):
    schema_version: Literal['0.2'] = '0.2'
    client_id: str = Field(min_length=1, pattern=r'^[A-Za-z0-9_-]+$')
    accounts: IntakeAccounts
    retirement_age_min: int = Field(ge=18,le=95)
    retirement_age_max: int = Field(ge=18,le=95)
    equity_min: Rate = Decimal('0')
    equity_max: Rate = Decimal('1')
    cpp: Benefit
    oas: Benefit
    gis: Benefit
    spouse_oas_status: Literal['receiving','not_receiving','unknown'] | None = None
    spouse_prior_year_income: Money | None = None
    prior_year_gis_income: Money | None = None
    pension_start_age: int | None = Field(None,ge=18,le=95)
    pension_indexation: Rate | None = None
    tuition_carryforward_federal: Money | None = None
    capital_loss_carryforward: Money | None = None
    business_income_basis: Literal['net_before_personal_tax'] = 'net_before_personal_tax'
    employment_income_basis: Literal['gross_before_deductions'] = 'gross_before_deductions'
    @model_validator(mode='after')
    def bounds(self):
        age=2026-self.birth_year
        if not age <= self.retirement_age_min <= self.retirement_age_max and self.status != 'retired':
            raise ValueError('retirement range must be ordered and not before current age')
        if self.retirement_age_min > self.retirement_age_max or self.equity_min > self.equity_max:
            raise ValueError('invalid bounds')
        if self.status=='retired' and self.retirement_age_min != self.retirement_age_max:
            raise ValueError('retired clients require fixed historical retirement age')
        if self.status=='retired' and self.retirement_age_max > age:
            raise ValueError('historical retirement age cannot be in future')
        if self.oas_residency_years is not None and self.oas_residency_years > age-18:
            raise ValueError('OAS residence years after age 18 exceed possible years')
        # Reject impossible retirement benefit histories before projection.
        birth_index=self.birth_year*12+self.birth_month-1
        for name,min_age in (('cpp',60),('oas',65),('gis',65)):
            benefit=getattr(self,name)
            if benefit.receiving and age<min_age:
                raise ValueError(f'{name} cannot be received before age {min_age}')
            if benefit.start_year is not None and benefit.start_year*12+benefit.start_month-1 < birth_index+12*min_age+1:
                raise ValueError(f'{name} start date precedes supported minimum commencement date')
        if self.gis.receiving and not self.oas.receiving:
            raise ValueError('GIS requires OAS')
        if self.gis.start_year is not None and self.oas.start_year is not None and (self.gis.start_year,self.gis.start_month)<(self.oas.start_year,self.oas.start_month):
            raise ValueError('GIS cannot start before OAS')
        return self

def readiness(p: IntakeProfile) -> list[str]:
    """Missing information for planned modules; not a legal eligibility decision."""
    missing=[]
    def check(path,value):
        if value is None: missing.append(path)
    for k in ('rrsp_room','tfsa_room','unused_rrsp_deductions','tfsa_withdrawals_previous_year'):
        check('accounts.'+k,getattr(p.accounts,k))
    check('fhsa_eligible',p.fhsa_eligible)
    if p.accounts.fhsa_open_year is not None or p.accounts.fhsa>0:
        for k in ('fhsa_room','fhsa_lifetime_contributions','fhsa_open_year','fhsa_lifetime_rrsp_transfers','fhsa_unused_deductions','fhsa_closed','fhsa_contributions_blocked','fhsa_history_confirmed'):
            check('accounts.'+k,getattr(p.accounts,k))
    if p.accounts.rrif>0: check('accounts.rrif_open_year',p.accounts.rrif_open_year)
    if not p.cpp.receiving: check('cpp_monthly_at_65',p.cpp_monthly_at_65)
    check('oas_residency_years',p.oas_residency_years)
    for k in ('cpp','oas','gis'):
        b=getattr(p,k)
        if b.receiving:
            for f in ('monthly_amount','start_year','start_month'): check(k+'.'+f,getattr(b,f))
    if p.marital_status in ('married','common_law'):
        for k in ('spouse_income','spouse_prior_year_income','spouse_oas_status'): check(k,getattr(p,k))
    if 2026-p.birth_year>=65: check('prior_year_gis_income',p.prior_year_gis_income)
    check('employer_pension_annual',p.employer_pension_annual)
    if p.employer_pension_annual:
        check('pension_start_age',p.pension_start_age); check('pension_indexation',p.pension_indexation)
    return missing
