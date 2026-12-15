"""Non-redeemable registered GIC overlay. Principal is a subset of account balance.
Beginning-year RRIF minimum can use opening liquid assets only. Any shortfall is
reported as financial infeasibility, not fabricated withdrawal or penalty estimate.
"""
from .release_a import *
from .financing_b import ReleaseBPlan
from typing import Literal

class RegisteredGICPolicy(Contract):
    opening:dict[str,tuple[ExistingGIC,...]]=Field(default_factory=dict)
    # Fractions of closing *liquid* balances to lock after cash-flow transactions.
    purchase_shares:dict[str,D]=Field(default_factory=dict)
    shares_by_year:dict[int,dict[str,D]]=Field(default_factory=dict)
    terms:GICTerms|None=None
    terms_by_year:dict[int,GICTerms]=Field(default_factory=dict)
    @model_validator(mode='after')
    def valid(self):
        if set(self.opening)-set(REGISTERED):raise ValueError('invalid registered GIC account')
        for shares in (self.purchase_shares,*self.shares_by_year.values()):
            if set(shares)-set(REGISTERED) or any(not x.is_finite() or not Z<=x<=ONE for x in shares.values()):raise ValueError('invalid registered GIC shares')
        if any(any(s.values()) for s in (self.purchase_shares,*self.shares_by_year.values())) and self.terms is None:raise ValueError('registered GIC terms required')
        return self

class ReadinessPlan(ReleaseBPlan):
    registered_gics:RegisteredGICPolicy=Field(default_factory=RegisteredGICPolicy)

class RegisteredBook:
    def __init__(self,q,plan):
        self.policy=plan.registered_gics;self.contracts={k:tuple(g.contract() for g in self.policy.opening.get(k,())) for k in REGISTERED}
        active=set(k for k,v in self.contracts.items() if v)|{k for s in (self.policy.purchase_shares,*self.policy.shares_by_year.values()) for k,v in s.items() if v}
        if active and ('INV02' not in q.preferences.permitted_opportunities or active-set(q.preferences.permitted_accounts)):raise ValueError('registered GIC opportunity/account permission required')
        if any(y<2026 or y>q.retirement.last_year for y in (*self.policy.shares_by_year,*self.policy.terms_by_year)):raise ValueError('registered GIC schedule outside working horizon')
        a=q.retirement.source.client_profile.accounts
        for k in REGISTERED:
            if self.principal(k)>getattr(a,k):raise ValueError('opening registered GIC principal exceeds existing account value')
    def principal(self,k):return sum((g.principal for g in self.contracts[k]),Z)
    def prepare(self,reg,targets,returns):
        y=reg.year;locked={k:self.principal(k) for k in REGISTERED}
        if any(locked[k]>getattr(reg,k) for k in REGISTERED):raise ArithmeticError('registered GIC opening reconciliation')
        due=Z if reg.rrif_open_year is None or reg.rrif_open_year==y else cents(reg.rrif*rrif_factor(reg.rrif_age_start))
        paid=min(due,reg.rrif-locked['rrif'])
        self.due,self.paid=due,paid;self.marks={};self.liquid_caps={};self.next={};self.interest={};self.maturity={}
        for k in REGISTERED:
            amount=getattr(reg,k)-(paid if k=='rrif' else Z);o,c=account_marks(amount-locked[k],targets[k],returns)
            interest=sum((g.payment(y)['interest'] for g in self.contracts[k]),Z);maturity=sum((g.payment(y)['principal_returned'] for g in self.contracts[k]),Z)
            self.next[k]=tuple(g for g in self.contracts[k] if g.maturity_year>y);self.interest[k]=interest;self.maturity[k]=maturity
            # GIC interest/maturity credited to liquid account at year-end, not household cash.
            if locked[k]:
                o=dict(o);c=dict(c);o['INV02']=locked[k];c['INV02']=locked[k]-maturity;c['INV01']=c.get('INV01',Z)+interest+maturity
            self.marks[k]=(o,c);self.liquid_caps[k]=sum(c.values(),Z)-(locked[k]-maturity)
        def growth(k,balance):
            expected=getattr(reg,k)-(paid if k=='rrif' else Z)
            if balance!=expected:raise ArithmeticError('registered growth chronology')
            return sum(self.marks[k][1].values(),Z)
        return growth
    def finish(self,result,year,allow_new):
        reg=result.registered_result;close=reg.next_state;contracts=dict(self.next)
        # The original rule transfers the whole FHSA / mandatory RRSP maturity
        # in kind; GIC contracts retain their rate, principal and maturity.
        if reg.fhsa_to_rrsp or reg.fhsa_to_rrif:
            k='rrsp' if reg.fhsa_to_rrsp else 'rrif';contracts[k]+=contracts['fhsa'];contracts['fhsa']=()
        if reg.rrsp_to_rrif:
            # Release B has no elective RRSP->RRIF conversion, only whole maturity.
            if close.rrsp and contracts['rrsp']:raise NotImplementedError('partial RRSP conversion with locked GICs')
            contracts['rrif']+=contracts['rrsp'];contracts['rrsp']=()
        purchases={};shares=self.policy.shares_by_year.get(year,self.policy.purchase_shares);terms=self.policy.terms_by_year.get(year,self.policy.terms)
        for k in REGISTERED:
            locked=sum((g.principal for g in contracts[k]),Z);balance=getattr(close,k)
            if locked>balance:raise ArithmeticError('locked registered principal spent')
            amount=cents((balance-locked)*shares.get(k,Z)) if allow_new else Z
            # Retain at least next year's minimum in opening liquid RRIF balance.
            if k=='rrif' and close.rrif_open_year is not None:
                required=cents(balance*rrif_factor(close.rrif_age_start));amount=min(amount,max(Z,balance-locked-required))
            if amount:
                if terms is None:raise ValueError('registered GIC quote missing')
                contracts[k]+=(GIC(amount,terms.annual_rate,year,terms.term_years),)
            purchases[k]=amount
        self.contracts=contracts
        return dict(interest=self.interest,maturity=self.maturity,purchases=purchases,locked={k:self.principal(k) for k in REGISTERED},contracts={k:[asdict(g) for g in self.contracts[k]] for k in REGISTERED},rrif_minimum_due=self.due,rrif_minimum_paid=self.paid,rrif_minimum_shortfall=self.due-self.paid)
