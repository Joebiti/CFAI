"""Basic CWB: ordinary cases, explicitly attested eligibility. Not a filing calculator.
Current-law baseline after 2026; proposed BCWB excluded.
"""
from dataclasses import dataclass
from decimal import Decimal as D
from .ledger import cents
from .personal_tax import check
from .parameters import load_parameters
Z=D(0)

@dataclass(frozen=True)
class CWBContext:
    """Caller confirms single/no children, ordinary working income and adjusted net income
    equals modeled net income, all eligibility conditions, no disability supplement.
    Valid basic ACWB receipts may be supplied separately. Annual settlement only.
    False is explicit ineligibility, not unknown.
    """
    eligible: bool
    advances_received: D = Z
    def __post_init__(self):
        if type(self.eligible) is not bool: raise ValueError('explicit CWB eligibility required')
        check(self.advances_received)
        if cents(self.advances_received)!=self.advances_received: raise ValueError('ACWB receipts require exact cents')

def basic_cwb(*,working_income:D,adjusted_net_income:D,year=2026,family=False):
    """Caller supplies already adjusted values and confirms statutory eligibility.
    Family computation is standalone only; no household or secondary-earner inference.
    """
    check(working_income,adjusted_net_income)
    if type(family) is not bool: raise ValueError('explicit family category required')
    p=load_parameters('cwb',year); cat='family' if family else 'single'
    benefit=min(D(p[cat+'_max']),D(p['phase_in_rate'])*max(Z,working_income-D(p['minimum_working_income'])))
    reduction=D(p['phase_out_rate'])*max(Z,adjusted_net_income-D(p[cat+'_phaseout']))
    return cents(max(Z,benefit-reduction))


@dataclass(frozen=True)
class CWBSettlement:
    entitlement: D
    advances: D
    line41500: D
    residual_credit: D
    cash_total: D

def settle_cwb(entitlement:D, advances:D=Z):
    """Ordinary valid basic ACWB only, Schedule 6 step 4. No recovery of
    valid excess advances; not erroneous-payment recovery or disability.
    Residual credit treated as cash in the entitlement year, not filing year.
    """
    check(entitlement,advances)
    if any(cents(v)!=v for v in (entitlement,advances)): raise ValueError('CWB settlement requires cents')
    offset=min(entitlement,advances)
    residual=entitlement-offset
    return CWBSettlement(entitlement,advances,offset,residual,advances+residual)
