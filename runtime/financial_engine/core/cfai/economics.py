"""Deterministic economic inputs and annual path adapters. Not a stochastic generator.
FP Canada geometric planning rates are not arithmetic distribution means.
All amounts CAD; annual returns are simple fractions, not percentages.
"""
from dataclasses import dataclass, replace, asdict
from decimal import Decimal as D, localcontext
from hashlib import sha256
from importlib.resources import files
import json
from .ledger import cents
from .investments import Distributions
from .annual_state import AnnualState, AnnualInputs
from .parameters import Indexation, ParameterProvider

Z, ONE = D(0), D(1)
ASSETS = ('short_term','fixed_income','canadian_equity','us_equity','international_equity','emerging_equity')
EQUITIES = ASSETS[2:]
VERSION = '5b.1'

def rate(v, low=-ONE, high=None, strict_low=False):
    if not isinstance(v,D) or not v.is_finite() or v<low or (strict_low and v==low) or (high is not None and v>high):
        raise ValueError('invalid finite Decimal rate')
    return v

def money(v):
    if not isinstance(v,D) or not v.is_finite() or cents(v)!=v: raise ValueError('exact cent amount required')
    return v

def real_return(nominal, inflation):
    rate(nominal); rate(inflation,strict_low=True)
    return (ONE+nominal)/(ONE+inflation)-ONE

@dataclass(frozen=True)
class AssetReturns:
    short_term: D
    fixed_income: D
    canadian_equity: D
    us_equity: D
    international_equity: D
    emerging_equity: D
    def __post_init__(self):
        for name in ASSETS: rate(getattr(self,name))

@dataclass(frozen=True)
class DistributionYields:
    """Opening-value yields, independent of realized total return, nonnegative.
    Fixed-income and short-term distributions are ordinary interest; Canadian
    equity distributions assumed eligible; foreign equity distributions ordinary.
    This is a proxy for a homogeneous balanced fund, not security-level taxation.
    """
    fixed_income: D
    canadian_equity: D
    us_equity: D
    international_equity: D
    emerging_equity: D
    def __post_init__(self):
        for name in ASSETS[1:]: rate(getattr(self,name),Z,ONE)

@dataclass(frozen=True)
class EquityMix:
    canadian_equity: D
    us_equity: D
    international_equity: D
    emerging_equity: D
    def __post_init__(self):
        for name in EQUITIES: rate(getattr(self,name),Z,ONE)
        if sum((getattr(self,n) for n in EQUITIES),Z)!=ONE: raise ValueError('equity weights must sum to one')
    def weights(self, equity):
        rate(equity,Z,ONE)
        return (ONE-equity, *(equity*getattr(self,n) for n in EQUITIES))

@dataclass(frozen=True)
class EconomicAssumptions:
    returns: AssetReturns
    yields: DistributionYields
    equity_mix: EquityMix
    inflation: D
    salary_growth: D
    business_growth: D
    discount_rate: D
    registered_fee: D
    taxable_fee: D
    cash_yield: D
    borrowing_reference: D
    label: str
    source: str
    def __post_init__(self):
        if not isinstance(self.returns,AssetReturns) or not isinstance(self.yields,DistributionYields) or not isinstance(self.equity_mix,EquityMix): raise ValueError('typed assumptions required')
        for x in (self.inflation,self.salary_growth,self.business_growth,self.discount_rate): rate(x,strict_low=True)
        for x in (self.registered_fee,self.taxable_fee): rate(x,Z,ONE)
        for x in (self.cash_yield,self.borrowing_reference): rate(x,Z)
        if not self.label or not self.source: raise ValueError('explicit provenance required')
    def manifest(self):
        return {'version':VERSION,'assumptions':asdict(self),'return_basis':'nominal_simple_geometric_planning_baseline','fee_basis':'opening_value_percentage_points','taxable_distribution_basis':'opening_value_cash_yield','cash_interest_basis':'opening_cash_taxable_interest','timing':'base_year_opening_prices; year_end_discount','source_status':'guideline_plus_explicit_model_choices'}
    @property
    def digest(self): return digest(self.manifest())
    def parameter_provider(self, *, ontario_collision_policy='reject'):
        # Explicit constant-policy bridge, not pathwise statutory CPI or actual wage indexing.
        return ParameterProvider(Indexation(self.inflation,self.inflation,self.salary_growth,self.inflation,ontario_collision_policy=ontario_collision_policy))


def digest(obj):
    return sha256(json.dumps(obj,sort_keys=True,separators=(',',':'),default=str).encode()).hexdigest()


def guideline_baseline(*, equity_mix, registered_fee, taxable_fee, cash_yield, business_growth, discount_rate):
    """No defaults for client/research choices. Bond return as coupon proxy; 33% equity baseline dividend fraction."""
    p=json.loads(files('cfai').joinpath('data/economics_2026.json').read_text())
    r=AssetReturns(**{k:D(v) for k,v in p['returns'].items()}); f=D(p['equity_dividend_fraction'])
    y=DistributionYields(r.fixed_income,*(getattr(r,k)*f for k in EQUITIES))
    return EconomicAssumptions(r,y,equity_mix,D(p['inflation']),D(p['wage_growth']),business_growth,discount_rate,registered_fee,taxable_fee,cash_yield,D(p['borrowing_reference']),p['edition'],p['source'])

@dataclass(frozen=True)
class EconomicYear:
    year: int
    returns: AssetReturns
    inflation: D
    salary_growth: D
    business_growth: D
    discount_rate: D
    def __post_init__(self):
        if type(self.year) is not int or not 2026<=self.year<=2199 or not isinstance(self.returns,AssetReturns): raise ValueError('invalid economic year')
        for x in (self.inflation,self.salary_growth,self.business_growth,self.discount_rate): rate(x,strict_low=True)

@dataclass(frozen=True)
class EconomicPath:
    assumptions: EconomicAssumptions
    years: tuple[EconomicYear,...]
    label: str
    def __post_init__(self):
        if not isinstance(self.assumptions,EconomicAssumptions) or not isinstance(self.years,tuple) or not self.years or not self.label: raise ValueError('explicit nonempty economic path required')
        if any(not isinstance(y,EconomicYear) for y in self.years): raise ValueError('invalid economic years')
        if [y.year for y in self.years]!=list(range(2026,2026+len(self.years))): raise ValueError('path must be contiguous from 2026')
    @property
    def digest(self): return digest({'assumption_digest':self.assumptions.digest,'label':self.label,'years':[asdict(y) for y in self.years]})
    def at(self,year):
        if type(year) is not int or not 2026<=year<2026+len(self.years): raise ValueError('year outside path')
        return self.years[year-2026]
    def factor(self,year,field,*,closing=False):
        self.at(year)
        if field not in ('inflation','salary_growth','business_growth','discount_rate'): raise ValueError('unsupported growth field')
        out=ONE
        for y in self.years[:year-2026+int(closing)]: out*=ONE+getattr(y,field)
        return out
    def nominal(self,amount,year,field='inflation'):
        return cents(money(amount)*self.factor(year,field))
    def real_closing(self,amount,year):
        return cents(money(amount)/self.factor(year,'inflation',closing=True))
    def present_value(self,amount,year):
        return cents(money(amount)/self.factor(year,'discount_rate',closing=True))


def constant_path(a,end_year,*,label='deterministic_guideline_baseline'):
    if type(end_year) is not int or not 2026<=end_year<=2199: raise ValueError('invalid end year')
    return EconomicPath(a,tuple(EconomicYear(y,a.returns,a.inflation,a.salary_growth,a.business_growth,a.discount_rate) for y in range(2026,end_year+1)),label)

@dataclass(frozen=True)
class PortfolioReturn:
    gross: D
    fee: D
    net: D
    interest_yield: D
    eligible_yield: D
    foreign_yield: D
    price: D
    @property
    def distribution_yield(self): return self.interest_yield+self.eligible_yield+self.foreign_yield


def portfolio_return(a, year, equity, *, taxable):
    if type(taxable) is not bool: raise ValueError('explicit account type required')
    weights=a.equity_mix.weights(equity)
    gross=sum((w*getattr(year.returns,k) for w,k in zip(weights,ASSETS[1:])),Z)
    fee=a.taxable_fee if taxable else a.registered_fee
    net=gross-fee
    interest=weights[0]*a.yields.fixed_income
    eligible=weights[1]*a.yields.canadian_equity
    foreign=sum((w*getattr(a.yields,k) for w,k in zip(weights[2:],EQUITIES[1:])),Z)
    price=net-interest-eligible-foreign
    rate(net)
    if taxable: rate(price) # reject impossible price+distribution paths; never clip silently
    return PortfolioReturn(gross,fee,net,interest,eligible,foreign,price)

@dataclass(frozen=True)
class EconomicApplication:
    inputs: AnnualInputs
    registered: PortfolioReturn
    taxable: PortfolioReturn
    cash_interest: D
    economic_digest: str


class UnsupportedEconomicRounding(ValueError):
    """Independent cent-rounded distributions cannot fit scenario closing value."""


def apply_economics(s: AnnualState, x: AnnualInputs, path: EconomicPath, *, equity: D):
    """Replace placeholders, never append to existing market/distribution inputs.
    Cash interest added to other ordinary income; callers must exclude cash interest there.
    Returns apply to opening assets only; no tax-aware rebalancing or asset-level tax lots.
    """
    y=path.at(s.registered.year); a=path.assumptions
    if x.economic_digest is not None or x.registered_return or x.taxable_price_return or x.distributions.total:
        raise ValueError('economic inputs must be zero placeholders to avoid double counting')
    r=portfolio_return(a,y,equity,taxable=False); t=portfolio_return(a,y,equity,taxable=True)
    v=s.taxable.value
    dist=Distributions(interest=cents(v*t.interest_yield),eligible_dividends=cents(v*t.eligible_yield),foreign_income=cents(v*t.foreign_yield))
    # Set marked value to the rounded total-return target less individually rounded distributions.
    # Avoid a cent mismatch and retain exact ledger conservation.
    target=cents(v*(ONE+t.net)); marked=target-dist.total
    if marked<0: raise UnsupportedEconomicRounding(f'{s.registered.year}: rounded distributions exceed total closing investment value')
    with localcontext() as ctx:
        ctx.prec=40
        price=marked/v-ONE if v else t.price
    cash_interest=cents(s.cash*a.cash_yield)
    path_id=path.digest
    return EconomicApplication(replace(x,registered_return=r.net,taxable_price_return=price,distributions=dist,other_cash_income=x.other_cash_income+cash_interest,economic_digest=path_id),r,t,cash_interest,path_id)


def guideline_arithmetic_mean(geometric, volatility, *, equity):
    """FP Canada approximation for research calibration only (not a generator).
    Volatility is annual simple-return standard deviation supplied by caller.
    Add back 0.5 percentage points for the published equity safety margin.
    Do not apply to custom rates lacking that margin.
    """
    rate(geometric,strict_low=True); rate(volatility,Z)
    if type(equity) is not bool: raise ValueError('explicit equity flag required')
    return geometric+(D('.005') if equity else Z)+volatility**2/2
