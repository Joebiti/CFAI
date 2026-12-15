"""Release B financing/property contracts, restricted Ontario residential scenario.
No lender approval, actual purchase, refinancing, CCA or foreclosure is implied.
"""
from dataclasses import dataclass, replace
from decimal import Decimal as D, ROUND_DOWN
from typing import Literal
from pydantic import Field, model_validator
from cfai.models import Money, Rate
from cfai.ledger import cents
from cfai.annual_state import DebtState
from cfai.mortgage import MortgageTerms, monthly_payment, mortgage_year
from .preferences import Contract, eligibility
from .release_a import Policy, Z, ONE

PROPERTY_DEBT='cfai2_rental_mortgage'

class CreditPlan(Contract):
    draw_year:int=Field(ge=2026,le=2199)
    draw:Money
    annual_principal_payment:Money=Z
    retry_if_blocked:bool=True
    income_purpose_confirmed:bool=False
    # Only dedicated, income-producing taxable investments; no cash or registered use.
    # Actual eligibility is also tested against the current investment target.
    collateral_confirmed_primary_residence_only:Literal[True]=True
    source:str=Field(min_length=1)

class RentalPlan(Contract):
    earliest_year:int=Field(ge=2026,le=2199)
    retry_if_blocked:bool=True
    mortgage_requested:Money|None=None
    mortgage_term_years:int=Field(default=5,ge=1,le=10)
    renewal_rate:Rate
    appreciation:D=Field(ge=-ONE,le=ONE,allow_inf_nan=False)
    sale_cost_rate:Rate
    acknowledge_hypothetical_financing:bool=False
    # Scope: Ontario resale, outside Toronto, Canadian eligible buyer, 1–2 units,
    # no personal use, CCA, HST, NRST or rebates; current costs fully deductible.
    scope_confirmed:Literal[True]
    source:str=Field(min_length=1)

class YearConditions(Contract):
    credit_rate:Rate|None=None
    mortgage_quote:Rate|None=None
    renewal_rate:Rate|None=None
    rental_appreciation:D|None=Field(default=None,ge=-ONE,le=ONE,allow_inf_nan=False)
    home_appreciation:D|None=Field(default=None,ge=-ONE,le=ONE,allow_inf_nan=False)
    vacancy:Rate|None=None
    extra_current_maintenance:Money=Z

class FinancingPolicy(Contract):
    credit:CreditPlan|None=None
    rental:RentalPlan|None=None
    # Opening affordability is a conservative research screen, not lender underwriting.
    rate_stress:Rate=D('.03')
    rent_recognition:Rate=D('.50')
    minimum_annual_margin:Money=Z
    conditions:dict[int,YearConditions]=Field(default_factory=dict)
    @model_validator(mode='after')
    def validate_conditions(self):
        if not self.rental and any(v.mortgage_quote is not None or v.renewal_rate is not None or v.rental_appreciation is not None or v.vacancy is not None or v.extra_current_maintenance for v in self.conditions.values()):raise ValueError('rental conditions require rental policy')
        if not self.credit and any(v.credit_rate is not None for v in self.conditions.values()):raise ValueError('credit rate conditions require credit policy')
        return self

class ReleaseBPlan(Policy):
    financing:FinancingPolicy=Field(default_factory=FinancingPolicy)

@dataclass(frozen=True)
class RentalHolding:
    acquisition_year:int
    value:D
    acb:D
    price:D
    closing_costs:D
    initial_reserve:D
    mortgage_original:D


def ltt(price):
    if price<Z or cents(price)!=price:raise ValueError('nonnegative price in cents required')
    prev=Z;total=Z
    for limit,rate in ((D(55000),D('.005')),(D(250000),D('.01')),(D(400000),D('.015')),(D(2000000),D('.02')),(price,D('.025'))):
        total+=max(Z,min(price,limit)-prev)*rate;prev=max(prev,limit)
    return cents(total)


def debt_ref(d):
    if d.mortgage:
        m=mortgage_year(d.balance,d.annual_rate,d.mortgage)
        return m.due,m.interest
    interest=cents(d.balance*d.annual_rate)
    return min(d.balance+interest,d.scheduled_payment),interest


def credit_headroom(facility, home, prior, balance, cumulative):
    # No readvance above the explicit client cumulative limit. Conservative cap
    # for new revolving credit: combined ceiling 65% (research constraint,
    # not a claim that every lender must use this identical screen).
    return max(Z,min(facility.approved_limit-balance,facility.client_max_new_draw-cumulative,
                     home*D('.65')-balance,home*min(facility.max_combined_ltv,D('.65'))-prior-balance)).quantize(D('.01'),rounding=ROUND_DOWN)


def rental_quote(terms, policy, price, other_costs, rate, reserve):
    loan=min(terms.maximum_mortgage,(price*(ONE-terms.minimum_down_payment)).quantize(D('.01'),rounding=ROUND_DOWN))
    # Conservative residential investment rule: at least 20% down, no mortgage insurance.
    loan=min(loan,(price*D('.80')).quantize(D('.01'),rounding=ROUND_DOWN))
    if policy.mortgage_requested is not None:loan=min(loan,policy.mortgage_requested)
    cost=ltt(price)+other_costs
    mortgage=None
    if loan:
        payment=monthly_payment(loan,rate,terms.amortization_months)
        mortgage=DebtState(PROPERTY_DEBT,loan,rate,Z,MortgageTerms(payment,terms.amortization_months,policy.mortgage_term_years*12,policy.renewal_rate,policy.mortgage_term_years*12,Z))
    return dict(price=price,mortgage=loan,down_payment=price-loan,land_transfer_tax=ltt(price),closing_costs=cost,required_cash=price-loan+cost+reserve,initial_reserve=reserve,debt=mortgage)


def validate_plan(q, plan):
    f=plan.financing;p=q.retirement.source.client_profile;pref=q.preferences
    last=q.retirement.last_year
    if any(y<2026 or y>last for y in f.conditions):raise ValueError('financing conditions outside working horizon')
    ids={d.id for d in p.debts}|({p.residence.mortgage.id} if p.residence and p.residence.mortgage else set())
    if PROPERTY_DEBT in ids:raise ValueError('reserved rental mortgage ID collision')
    # Even a zero-draw strategy cannot erase a supplied opening liability.
    if pref.secured_credit and pref.secured_credit.opening_balance:
        facility=pref.secured_credit; matches=[d for d in p.debts if d.id==facility.facility_id]
        if len(matches)!=1 or matches[0].balance!=facility.opening_balance or matches[0].annual_rate!=facility.annual_rate:raise ValueError('opening credit must reconcile to existing debt')
    if f.credit:
        c=f.credit;facility=pref.secured_credit
        if not pref.confirmed or not pref.allow_secured_borrowing or pref.risk_tolerance=='conservative' or facility is None or not facility.lender_confirmed or not p.residence or 'taxable' not in pref.permitted_accounts:raise ValueError('confirmed secured facility, homeowner, taxable permission and risk consent required')
        if c.draw_year>last or c.draw>facility.client_max_new_draw:raise ValueError('credit policy outside horizon or client limit')
        if facility.collateral_id!='primary_residence' or facility.collateral_value!=p.residence.market_value or facility.prior_secured_balance!=(p.residence.mortgage.balance if p.residence.mortgage else Z):raise ValueError('collateral or prior secured debt does not reconcile to primary residence')
        if facility.facility_id==PROPERTY_DEBT or (p.residence.mortgage and facility.facility_id==p.residence.mortgage.id):raise ValueError('credit facility ID conflicts with mortgage')
        matches=[d for d in p.debts if d.id==facility.facility_id]
        if facility.opening_balance:
            if len(matches)!=1 or matches[0].balance!=facility.opening_balance or matches[0].annual_rate!=facility.annual_rate:raise ValueError('opening credit must reconcile to existing debt; cannot invent liability')
            if matches[0].annual_payment!=min(facility.opening_balance+cents(facility.opening_balance*facility.annual_rate),cents(facility.opening_balance*facility.annual_rate)+c.annual_principal_payment):raise ValueError('opening credit payment conflicts with plan')
        elif matches:raise ValueError('unused facility ID already exists as debt')
    if f.rental:
        t=pref.property_opportunity;rp=f.rental
        if not pref.confirmed or not pref.allow_property or 'INV12' not in pref.permitted_opportunities or t is None:raise ValueError('property investment consent and terms required')
        if rp.earliest_year>last:raise ValueError('property acquisition outside horizon')
        if t.financing_status=='hypothetical' and not rp.acknowledge_hypothetical_financing:raise ValueError('hypothetical financing must be acknowledged')
        if t.closing_costs<ltt(t.purchase_price):raise ValueError('closing cost estimate omits Ontario LTT')
        if rp.mortgage_requested is not None and rp.mortgage_requested>t.maximum_mortgage:raise ValueError('requested mortgage exceeds stated limit')
    return f
