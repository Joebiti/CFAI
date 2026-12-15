"""Ordinary earnings-history CPP estimate, NOT an official entitlement decision.
Annualized gross pensionable salary assigned uniformly to eligible months.
No child/disability drop-ins, credit splitting, QPP, prior pension or arrears.
"""
from dataclasses import dataclass
from decimal import Decimal as D, ROUND_CEILING
from .ledger import cents
from .retirement import cpp_factor, start_month_at_age, month_id, months_paid
Z=D(0)
# CRA historical ceilings (2026/27 and later use the projection provider).
YMPE=dict(zip(range(1966,2026),map(D,[5000,5000,5100,5200,5300,5400,5500,5600,6600,7400,8300,9300,10400,11700,13100,14700,16500,18500,20800,23400,25800,25900,26500,27700,28900,30500,32200,33400,34400,34900,35400,35800,36900,37400,37600,38300,39100,39900,40500,41100,42100,43700,44900,46300,47200,48300,50100,51100,52500,53600,54900,55300,55900,57400,58700,61600,64900,66600,68500,71300])))
YBE=dict(zip(range(1966,1997),map(D,[600]*8+[700,700,800,900,1000,1100,1300,1400,1600,1800,2000,2300,2500,2500,2600,2700,2800,3000,3200,3300,3400,3400,3500])))
YAMPE={2024:D(73200),2025:D(81200)}
PHASE={2019:D('.15'),2020:D('.3'),2021:D('.5'),2022:D('.75')}
@dataclass(frozen=True)
class EarningsYear:
    year:int
    annualized_earnings:D
    def __post_init__(self):
        if type(self.year) is not int or not 1966<=self.year<=2025 or not isinstance(self.annualized_earnings,D) or not self.annualized_earnings.is_finite() or self.annualized_earnings<0 or cents(self.annualized_earnings)!=self.annualized_earnings: raise ValueError('invalid historical CPP earnings')
@dataclass(frozen=True)
class CPPEarningsPolicy:
    history:tuple[EarningsYear,...]
    ordinary_history_confirmed:bool
    def __post_init__(self):
        if self.ordinary_history_confirmed is not True or type(self.history) is not tuple or any(not isinstance(x,EarningsYear) for x in self.history): raise ValueError('confirm ordinary earnings history')
        if tuple(x.year for x in self.history)!=tuple(sorted(set(x.year for x in self.history))): raise ValueError('CPP years must be unique and ordered')
    def validate(self,p,s,ctx):
        if p.cpp.receiving or ctx.prb_policy or not ctx.ordinary_cpp_projection or p.status!='employee' or p.business_net_income or p.birth_year+18<1966:
            raise NotImplementedError('earnings CPP estimate requires ordinary prospective single-source employee, no PRB')
        first=p.birth_year+18+(p.birth_month==12)
        if tuple(x.year for x in self.history)!=tuple(range(first,2026)): raise ValueError('complete CPP history including zero years required')
        if s.cpp_age<s.retirement_age: raise NotImplementedError('earnings CPP estimate does not cover work after commencement')
@dataclass(frozen=True)
class CPPEstimate:
    start_year:int
    start_month:int
    contributory_months:int
    post65_dropped:int
    general_dropped:int
    base_months:int
    mpe_average:D
    base_monthly:D
    first_monthly:D
    second_monthly:D
    factor:D
    monthly_at_start:D
    def annual(self,year,benefit_cpi):
        if year<self.start_year:return Z
        return cents(self.monthly_at_start*(1+benefit_cpi)**(year-self.start_year))*months_paid(year,self.start_year,self.start_month)

def estimate_cpp(p,s,policy,path,provider):
    """Nominal commencement-year estimate, wage-indexed to start then CPI indexed.
    Monthly ratio allocation approximates statutory annual deemed earnings; no official award claim.
    """
    sy,sm=start_month_at_age(p.birth_year,p.birth_month,s.cpp_age)
    def ceiling(y):
        return YMPE[y] if y<2026 else D(provider.for_year(y).data('payroll')['cpp']['ympe'])
    def upper(y):
        return YAMPE.get(y,ceiling(y)) if y<2026 else D(provider.for_year(y).data('payroll')['cpp']['yampe'])
    hist={x.year:x.annualized_earnings for x in policy.history}
    base=[];first=[];second=[]
    begin=month_id(p.birth_year+18,p.birth_month)+1
    stop=month_id(sy,sm)
    # Contributory period ends before age 70 birthday month (s49), not payroll eligibility.
    stop=min(stop,month_id(p.birth_year+70,p.birth_month))
    after65=max(0,stop-month_id(p.birth_year+65,p.birth_month))
    for m in range(begin,stop):
        y=m//12
        earn=hist[y] if y<2026 else (path.nominal(p.employment_income,y,'salary_growth') if y-p.birth_year<s.retirement_age else Z)
        cap=ceiling(y); b=min(earn,cap)/cap if earn>YBE.get(y,D(3500)) else Z
        base.append(b)
        if y>=2019:first.append(b*PHASE.get(y,D(1)))
        if y>=2024:second.append(max(Z,min(earn,upper(y))-cap)/cap)
    n=len(base); post=min(after65,max(0,n-120)); base=sorted(base)[post:]
    drop=min(int((D(len(base))*D('.17')).to_integral_value(rounding=ROUND_CEILING)),max(0,len(base)-120));base=base[drop:]
    mpe=sum((ceiling(y) for y in range(sy-4,sy+1)),Z)/5
    a=mpe/12*D('.25')*sum(base,Z)/max(120,len(base))
    b=mpe/12*D('.0833')*sum(sorted(first,reverse=True)[:480],Z)/480
    c=mpe/12*D('.3333')*sum(sorted(second,reverse=True)[:480],Z)/480
    factor=cpp_factor(12*(s.cpp_age-65))
    return CPPEstimate(sy,sm,n,post,drop,len(base),mpe,a,b,c,factor,cents((a+b+c)*factor))
