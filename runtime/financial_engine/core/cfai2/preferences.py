"""Phase 2 contracts. Eligibility means permission to explore, never approval or suitability."""
from dataclasses import dataclass, asdict
from decimal import Decimal as D, ROUND_DOWN
from typing import Literal
import json
from pydantic import BaseModel, ConfigDict, Field, model_validator
from cfai.models import Money, Rate
from cfai.projection import _canonical, _unique, _constant
from .preretirement import RetirementRequest

Z=D(0)
class Contract(BaseModel):
    model_config=ConfigDict(extra='forbid',frozen=True,strict=True)
    @classmethod
    def from_json(cls,payload):
        json.loads(payload,object_pairs_hook=_unique,parse_constant=_constant)
        return cls.model_validate_json(payload,strict=True)
    def canonical_json(self): return _canonical(self.model_dump(mode='json'))

@dataclass(frozen=True)
class Opportunity:
    id: str
    label: str
    kind: str
    accounts: tuple[str,...]
    risk_factors: tuple[str,...]
    tax_basis: str
    liquidity: str
    factor: str | None
    status: str
    equity_like: bool=False

AC=('rrsp','tfsa','fhsa','rrif','taxable')
# Each calibrated factor appears only once in the default financial universe.
REGISTRY={x.id:x for x in (
    Opportunity('INV01','Cash and savings','financial',AC,('inflation','reinvestment'),'interest','liquid','short_term','source_linked'),
    Opportunity('INV02','GICs','financial',AC,('inflation','reinvestment','lockup','issuer'),'interest','term_dependent',None,'needs_calibration'),
    Opportunity('INV03','Government bonds','financial',AC,('duration','inflation','interest_rate'),'interest_and_capital_gain','market_liquid',None,'needs_calibration'),
    Opportunity('INV04','Corporate bonds','financial',AC,('duration','credit','interest_rate'),'interest_and_capital_gain','market_liquid',None,'needs_calibration'),
    Opportunity('INV05','Canadian equity ETFs','financial',AC,('market','concentration'),'eligible_dividend_proxy_and_gain','market_liquid','canadian_equity','source_linked',True),
    Opportunity('INV06','US equity ETFs','financial',AC,('market','currency'),'foreign_income_and_gain','market_liquid','us_equity','source_linked',True),
    Opportunity('INV07','International equity ETFs','financial',AC,('market','currency'),'foreign_income_and_gain','market_liquid','international_equity','source_linked',True),
    Opportunity('INV08','Emerging market ETFs','financial',AC,('market','currency','political'),'foreign_income_and_gain','market_liquid','emerging_equity','source_linked',True),
    Opportunity('INV09','Dividend ETFs','financial',AC,('market','dividend_cut','concentration'),'distribution_character_required','market_liquid',None,'needs_calibration',True),
    Opportunity('INV10','Growth and sector ETFs','financial',AC,('market','sector_concentration'),'distribution_character_required','market_liquid',None,'needs_calibration',True),
    Opportunity('INV11','REITs and REIT ETFs','financial',AC,('market','property','interest_rate','distribution_cut'),'distribution_character_and_return_of_capital_required','market_liquid',None,'needs_calibration',True),
    Opportunity('INV12','Direct investment property','property',(),('vacancy','maintenance','price','interest_rate','illiquidity','concentration'),'net_rental_income_and_disposition','illiquid',None,'future_engine'),
    Opportunity('INV13','Property acquisition savings','capital_use',(),('inflation','opportunity_cost'),'interest','liquid_or_term_dependent',None,'future_engine'),
    Opportunity('INV14','Accelerated debt repayment','capital_use',(),('liquidity','opportunity_cost','prepayment_limit'),'avoided_interest_not_investment_income','irreversible_or_contract_dependent',None,'future_engine'),
    Opportunity('INV15','Broad fixed-income portfolio','financial',AC,('duration','credit','interest_rate'),'interest_and_gain_proxy','market_liquid','fixed_income','source_linked'),
)}
BASE_ASSETS=tuple(x.id for x in REGISTRY.values() if x.factor)
FINANCIAL=tuple(x.id for x in REGISTRY.values() if x.kind=='financial')
ACCOUNTS=('rrsp','tfsa','fhsa','rrif','taxable')
class SecuredCredit(Contract):
    facility_id: str=Field(min_length=1)
    approved_limit: Money
    opening_balance: Money
    annual_rate: Rate
    client_max_new_draw: Money
    collateral_id: str=Field(min_length=1)
    collateral_value: Money
    prior_secured_balance: Money
    max_combined_ltv: Rate
    lender_confirmed: bool
    @model_validator(mode='after')
    def limits(self):
        if not self.collateral_value or not self.max_combined_ltv or not self.approved_limit or self.opening_balance>self.approved_limit or self.client_max_new_draw>self.approved_limit-self.opening_balance:
            raise ValueError('invalid credit or collateral limits')
        return self
    @property
    def opening_draw_capacity(self):
        if not self.lender_confirmed:return Z
        return max(Z,min(self.approved_limit-self.opening_balance,self.client_max_new_draw,self.collateral_value*self.max_combined_ltv-self.prior_secured_balance-self.opening_balance)).quantize(D(".01"),rounding=ROUND_DOWN)

class PropertyOpportunity(Contract):
    opportunity_id: str=Field(min_length=1)
    purchase_price: Money
    minimum_down_payment: Rate
    closing_costs: Money
    initial_reserve: Money
    annual_gross_rent: Money
    annual_operating_cost: Money
    annual_vacancy: Rate
    annual_mortgage_rate: Rate
    amortization_months: int=Field(ge=12,le=600)
    maximum_mortgage: Money
    financing_status: Literal['hypothetical','lender_confirmed','cash_only']
    @model_validator(mode='after')
    def terms(self):
        if not self.purchase_price or not self.minimum_down_payment or self.maximum_mortgage>self.purchase_price*(1-self.minimum_down_payment):raise ValueError('invalid property funding assumptions')
        if self.financing_status=='cash_only' and self.maximum_mortgage:raise ValueError('cash-only property cannot have mortgage')
        return self
    @property
    def minimum_opening_cash(self):return self.purchase_price-self.maximum_mortgage+self.closing_costs+self.initial_reserve

class Preferences(Contract):
    confirmed: bool=False
    risk_tolerance: Literal['conservative','moderate','aggressive'] | None=None
    investment_style: Literal['passive','active','no_preference'] | None=None
    permitted_opportunities: tuple[str,...]=()
    permitted_accounts: tuple[Literal['rrsp','tfsa','fhsa','rrif','taxable'],...]=()
    income_stability: Literal['stable','variable','uncertain'] | None=None
    minimum_reserve_months: int=Field(default=3,ge=0,le=36)
    max_equity_like_weight: Rate | None=None
    max_single_equity_like_weight: Rate | None=None
    minimum_path_success: Rate | None=None
    allow_secured_borrowing: bool=False
    secured_credit: SecuredCredit | None=None
    allow_property: bool=False
    property_opportunity: PropertyOpportunity | None=None
    @model_validator(mode='after')
    def coherent(self):
        if len(set(self.permitted_opportunities))!=len(self.permitted_opportunities) or set(self.permitted_opportunities)-REGISTRY.keys():raise ValueError('unknown or duplicate investment ID')
        if len(set(self.permitted_accounts))!=len(self.permitted_accounts):raise ValueError('duplicate accounts')
        if self.confirmed and (self.risk_tolerance is None or self.investment_style is None or self.income_stability is None):raise ValueError('confirmed preferences require risk, style and income stability')
        if not self.allow_secured_borrowing and self.secured_credit is not None:raise ValueError('credit terms require express consent')
        if not self.allow_property and (self.property_opportunity is not None or set(self.permitted_opportunities)&{'INV12','INV13'}):raise ValueError('property terms or opportunities require express consent')
        return self

class InvestmentRequest(Contract):
    schema_version: Literal['cfai2.3']='cfai2.3'
    retirement: RetirementRequest
    preferences: Preferences=Field(default_factory=Preferences)
    @classmethod
    def migrate(cls,request):
        if not isinstance(request,RetirementRequest):raise TypeError('Phase 1 request required')
        return cls(retirement=request)

# Provisional, explicitly not suitability standards; no minimum risky exposure.
PROFILE_CAP={'conservative':D('.40'),'moderate':D('.70'),'aggressive':D('1')}
PROFILE_SINGLE={'conservative':D('.25'),'moderate':D('.40'),'aggressive':D('.60')}
PROFILE_SUCCESS={'conservative':D('.99'),'moderate':D('.97'),'aggressive':D('.95')}

def capacity(q: InvestmentRequest):
    p=q.retirement.source.client_profile; pref=q.preferences
    cash=p.accounts.cash; essential=p.annual_essential_expenses
    debt=sum((d.annual_payment for d in p.debts),Z)
    if p.residence and p.residence.mortgage:debt+=p.residence.mortgage.monthly_payment*12
    reserve=max(p.cash_reserve,(essential+debt)*D(pref.minimum_reserve_months)/12)
    cap=PROFILE_CAP.get(pref.risk_tolerance,Z)
    # A conservative screening cap, not a forecast of after-tax surplus.
    if cash<reserve or pref.income_stability in ('variable','uncertain'):cap=min(cap,D('.40') if cash<reserve else D('.70'))
    if pref.max_equity_like_weight is not None:cap=min(cap,pref.max_equity_like_weight)
    single=min(cap,PROFILE_SINGLE.get(pref.risk_tolerance,Z))
    if pref.max_single_equity_like_weight is not None:single=min(single,pref.max_single_equity_like_weight)
    success=max(q.retirement.feasibility.minimum_path_success,PROFILE_SUCCESS.get(pref.risk_tolerance,D(1)),pref.minimum_path_success or Z)
    return dict(required_opening_reserve=reserve,opening_cash=cash,opening_cash_above_reserve=max(Z,cash-reserve),required_annual_debt_payments=debt,maximum_equity_like_weight=cap,maximum_single_equity_like_weight=single,minimum_path_success=success,opening_reserve_gap=max(Z,reserve-cash),status='provisional_research_screen_not_suitability')

def eligibility(q: InvestmentRequest, calibrated=BASE_ASSETS):
    pref=q.preferences;p=q.retirement.source.client_profile;c=capacity(q); result={}
    for k,o in REGISTRY.items():
        status='explore';reason='permitted_for_research'
        if not pref.confirmed:status,reason='excluded','preferences_not_confirmed'
        elif k not in pref.permitted_opportunities:status,reason='excluded','client_excluded'
        elif o.kind=='financial':
            if not set(o.accounts)&set(pref.permitted_accounts):status,reason='excluded','no_permitted_account'
            elif o.equity_like and c['maximum_equity_like_weight']==0:status,reason='excluded','zero_equity_cap'
            elif k not in calibrated:status,reason='pending','missing_independent_calibration'
            else:status,reason='explore','portfolio_construction_only'
        elif k in ('INV12','INV13'):
            if not pref.allow_property:status,reason='excluded','property_not_permitted'
            elif not pref.property_opportunity:status,reason='pending','property_terms_required'
            else:status,reason='conditional','future_funding_and_affordability_required'
        elif k=='INV14':
            if not (any(d.balance>0 for d in p.debts) or (p.residence and p.residence.mortgage and p.residence.mortgage.balance>0)):status,reason='excluded','no_opening_debt'
            else:status,reason='conditional','prepayment_rules_and_future_cash_required'
        result[k]=dict(status=status,reason=reason,risk_factors=o.risk_factors)
    facility=pref.secured_credit
    if not pref.confirmed or not pref.allow_secured_borrowing:credit=('excluded','consent_required')
    elif pref.risk_tolerance=='conservative':credit=('excluded','provisional_conservative_policy')
    elif facility is None or not facility.lender_confirmed:credit=('pending','confirmed_terms_required')
    elif not facility.opening_draw_capacity:credit=('conditional','no_opening_headroom_future_review_required')
    else:credit=('conditional','affordability_and_tracing_required')
    return dict(opportunities=result,secured_credit=dict(status=credit[0],reason=credit[1],opening_draw_capacity=facility.opening_draw_capacity if facility and credit[0]=='conditional' else Z,risk_factors=('interest_rate','collateral','financial_distress','leverage')),capacity=c,style_supported=pref.investment_style!='active',execution_status='contracts_only_no_new_financial_transactions')

class AllocationIntent(Contract):
    """Unfunded policy candidate; no purchase, borrowing or contribution is executed."""
    financial_share: Rate
    property_savings_share: Rate=Z
    debt_repayment_share: Rate=Z
    retained_cash_share: Rate=Z
    property_acquisition_allowed: bool=False
    max_new_secured_draw: Money=Z
    @model_validator(mode='after')
    def total(self):
        if self.financial_share+self.property_savings_share+self.debt_repayment_share+self.retained_cash_share!=1:raise ValueError('capital shares must sum exactly to 1')
        return self
    def check(self,q,calibrated=BASE_ASSETS):
        e=eligibility(q,calibrated);o=e['opportunities']
        if not q.preferences.confirmed:raise ValueError('confirm preferences first')
        if q.preferences.investment_style=='active':raise ValueError('active security selection unsupported')
        if self.financial_share and not any(o[k]['status']=='explore' for k in FINANCIAL):raise ValueError('no eligible calibrated financial assets')
        if self.property_savings_share and o['INV13']['status']!='conditional':raise ValueError('property savings not eligible')
        if self.property_acquisition_allowed and o['INV12']['status']!='conditional':raise ValueError('property acquisition not eligible')
        if self.debt_repayment_share and o['INV14']['status']!='conditional':raise ValueError('debt repayment not eligible')
        if self.max_new_secured_draw and (e['secured_credit']['status']!='conditional' or self.max_new_secured_draw>e['secured_credit']['opening_draw_capacity']):raise ValueError('secured draw not eligible at opening')
        return self

def registry_json():return [asdict(x) for x in REGISTRY.values()]
