from typing import Literal, Annotated
from decimal import Decimal
from pydantic import BaseModel, ConfigDict, Field, model_validator
Money = Annotated[Decimal, Field(ge=0, allow_inf_nan=False, decimal_places=2)]
Rate = Annotated[Decimal, Field(ge=0, le=1, allow_inf_nan=False)]
class Strict(BaseModel):
    model_config = ConfigDict(extra='forbid', frozen=True)
class Accounts(Strict):
    cash: Money
    rrsp: Money
    tfsa: Money
    rrif: Money
    fhsa: Money
    taxable: Money
    taxable_acb: Money
    rrsp_room: Money | None = None
    tfsa_room: Money | None = None
    fhsa_room: Money | None = None
    unused_rrsp_deductions: Money | None = None
class Debt(Strict):
    id: str = Field(min_length=1)
    balance: Money
    annual_rate: Rate
    annual_payment: Money
class Mortgage(Strict):
    id: str = Field(min_length=1)
    balance: Money
    annual_rate: Rate
    monthly_payment: Money
    amortization_months: int = Field(ge=1,le=600)
    term_months: int = Field(ge=1,le=600)
    renewal_rate: Rate
    renewal_term_months: int = Field(ge=1,le=600)
    annual_extra_limit: Money = Decimal(0)
    @model_validator(mode='after')
    def terms_valid(self):
        if not self.balance or not self.monthly_payment: raise ValueError('positive existing mortgage balance and payment required')
        return self
class Residence(Strict):
    market_value: Money
    annual_appreciation: Annotated[Decimal, Field(ge=-1,le=1,allow_inf_nan=False)]
    expenses_include_housing_costs: Literal[True]
    expenses_exclude_debt_payments: Literal[True]
    mortgage: Mortgage | None = None
    @model_validator(mode='after')
    def positive_value(self):
        if not self.market_value: raise ValueError('existing residence must have positive opening value')
        return self
class Profile(Strict):
    schema_version: Literal['0.1'] = '0.1'
    province: Literal['ON'] = 'ON'
    currency: Literal['CAD'] = 'CAD'
    base_year: Literal[2026] = 2026
    birth_year: int = Field(ge=1931, le=2008)
    birth_month: int = Field(ge=1, le=12)
    status: Literal['employee','self_employed','retired','mixed']
    marital_status: Literal['single','married','common_law','separated','divorced','widowed']
    dependants: int = Field(ge=0)
    employment_income: Money
    business_net_income: Decimal = Field(allow_inf_nan=False, decimal_places=2)
    annual_essential_expenses: Money
    annual_discretionary_expenses: Money
    retirement_expenses: Money
    cash_reserve: Money
    accounts: Accounts
    debts: tuple[Debt,...] = ()
    residence: Residence | None = None
    cpp_monthly_at_65: Money | None = None
    oas_residency_years: int | None = Field(default=None,ge=0,le=77)
    employer_pension_annual: Money | None = None
    spouse_income: Money | None = None
    fhsa_eligible: bool | None = None
    @model_validator(mode='after')
    def unique_debts(self):
        if len({d.id for d in self.debts}) != len(self.debts): raise ValueError('duplicate debt ID')
        if self.residence and self.residence.mortgage and self.residence.mortgage.id in {d.id for d in self.debts}: raise ValueError('duplicate mortgage debt ID')
        return self
class Strategy(Strict):
    retirement_age: int = Field(ge=18,le=95)
    cpp_age: int = Field(ge=60,le=70)
    oas_age: int = Field(ge=65,le=70)
    rrsp_share: Rate
    tfsa_share: Rate
    fhsa_share: Rate
    equity_working: Rate
    equity_retired: Rate
    withdrawal_policy: Literal['taxable_first','registered_first','tfsa_first']
    # Fraction of remaining post-settlement cash above reserve, not a fourth
    # registered allocation share. Zero preserves the Phase 5G strategy.
    taxable_surplus_share: Rate = Decimal(0)
    debt_surplus_share: Rate = Decimal(0) # after registered contributions and obligations, before taxable purchases
    retirement_draw_real: Money = Decimal(0) # annual total gross RRSP/RRIF target in base-year dollars
    fhsa_rrsp_transfer_target: Money = Decimal(0) # annual nominal direct transfer cap; cash contributions first
    retirement_draw_end_age: int | None = Field(default=None,ge=18,le=96) # exclusive age
    @model_validator(mode='after')
    def shares(self):
        if self.rrsp_share+self.tfsa_share+self.fhsa_share>1: raise ValueError('allocation exceeds surplus')
        return self
