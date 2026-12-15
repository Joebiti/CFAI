"""Annual IID correlated lognormal gross-return scenarios. Research only.
Risk inputs are simple annual return standard deviations and correlations;
means are geometric nominal planning assumptions, not historical forecasts.
No filtering, winsorization, or redraw of economically unsupported paths.
"""
from dataclasses import dataclass, asdict
from decimal import Decimal as D, Context, localcontext
from hashlib import sha256
from math import exp, expm1, isfinite, log, log1p, sqrt
from random import Random
from .economics import ASSETS, AssetReturns, EconomicYear, EconomicPath, EconomicAssumptions, digest

FACTORS=(*ASSETS,'inflation')
VERSION='annual_iid_lognormal_simple_moments_v1'
CTX=Context(prec=28)
QUANT=D('0.000000000001')

def _number(x):
    if not isinstance(x,D) or not x.is_finite(): raise ValueError('finite Decimal risk inputs required')
    v=float(x)
    if not isfinite(v): raise ValueError('risk input outside float range')
    return v

@dataclass(frozen=True)
class RiskSpec:
    volatility: tuple[D,...]
    correlation: tuple[tuple[D,...],...]
    source: str
    status: str
    def __post_init__(self):
        n=len(FACTORS)
        if not isinstance(self.volatility,tuple) or len(self.volatility)!=n or not isinstance(self.correlation,tuple) or len(self.correlation)!=n or any(not isinstance(r,tuple) or len(r)!=n for r in self.correlation): raise ValueError('risk dimensions must match FACTORS')
        if self.status not in ('provisional','source_linked_unverified') or not isinstance(self.source,str) or not self.source.strip(): raise ValueError('explicit unverified risk provenance required')
        for i,s in enumerate(self.volatility):
            if not 0<=_number(s)<=1: raise ValueError('volatility must be in [0,1]')
            for j,r in enumerate(self.correlation[i]):
                if not -1<=_number(r)<=1 or r!=self.correlation[j][i] or (i==j and r!=1): raise ValueError('invalid correlation matrix')
                if i!=j and (s==0 or self.volatility[j]==0) and r!=0: raise ValueError('zero-volatility correlations must be zero off diagonal')
        _cholesky(tuple(tuple(float(r) for r in row) for row in self.correlation))
    @property
    def fingerprint(self): return digest({'version':VERSION,'factors':FACTORS,**asdict(self)})
    @classmethod
    def from_mapping(cls,obj):
        if set(obj)!={'factors','volatility','correlation','source','status'} or tuple(obj['factors'])!=FACTORS: raise ValueError('risk schema/factor order mismatch')
        def dec(s):
            if not isinstance(s,str): raise ValueError('risk numbers must be decimal strings')
            return D(s)
        return cls(tuple(map(dec,obj['volatility'])),tuple(tuple(map(dec,r)) for r in obj['correlation']),obj['source'],obj['status'])

def _cholesky(a):
    """Strict positive definite requirement; no silent nearest-PSD repair."""
    n=len(a); l=[[0.]*n for _ in range(n)]
    for i in range(n):
        for j in range(i+1):
            v=a[i][j]-sum(l[i][k]*l[j][k] for k in range(j))
            if i==j:
                if v<=1e-12: raise ValueError('correlation matrix is not strictly positive definite')
                l[i][j]=sqrt(v)
            else: l[i][j]=v/l[j][j]
    return tuple(tuple(r) for r in l)

@dataclass(frozen=True)
class Calibration:
    log_means: tuple[float,...]
    log_sigmas: tuple[float,...]
    log_correlation: tuple[tuple[float,...],...]
    arithmetic_means: tuple[float,...]
    cholesky: tuple[tuple[float,...],...]

def calibrate(a: EconomicAssumptions,spec: RiskSpec,*,mean_policy="retain_geometric"):
    """Exact conversion of geometric means, simple SD and Pearson correlations.
    If target correlations cannot be realized by a Gaussian log-return copula,
    reject the entire specification rather than silently change correlations.
    """
    g=tuple(_number(getattr(a.returns,k)) for k in ASSETS)+(_number(a.inflation),)
    if any(x<=-1 for x in g): raise ValueError('geometric mean must exceed -100%')
    vol=tuple(map(_number,spec.volatility)); mu=tuple(log1p(x) for x in g)
    if mean_policy not in ("retain_geometric","restore_equity_margin"): raise ValueError("unknown mean policy")
    if mean_policy=="restore_equity_margin":
        # Sensitivity: restore published 0.5 pp equity margin on geometric targets;
        # exact lognormal conversion, not the FP Canada arithmetic approximation.
        g=tuple(x+.005 if k in ASSETS[2:] else x for k,x in zip(FACTORS,g))
        mu=tuple(log1p(x) for x in g)
    # Solve y(y-1) = s² / (1+g)², y=exp(log variance).
    # Stable form for small s, avoiding subtraction of near-equal values.
    var=tuple(log1p(2*(s/(1+x))**2/(1+sqrt(1+4*(s/(1+x))**2))) for x,s in zip(g,vol))
    sig=tuple(sqrt(v) for v in var); means=tuple(exp(m+v/2) for m,v in zip(mu,var))
    n=len(g); corr=[[0.]*n for _ in range(n)]
    for i in range(n):
        corr[i][i]=1.
        for j in range(i):
            r=float(spec.correlation[i][j]); v=0.
            if sig[i] and sig[j]:
                arg=r*vol[i]*vol[j]/(means[i]*means[j])
                if arg<=-1: raise ValueError('infeasible lognormal covariance')
                v=log1p(arg)/(sig[i]*sig[j])
                if abs(v)>=1: raise ValueError('infeasible lognormal correlation')
            corr[i][j]=corr[j][i]=v
    corr=tuple(tuple(r) for r in corr)
    return Calibration(mu,sig,corr,tuple(m-1 for m in means),_cholesky(corr))

@dataclass(frozen=True)
class ScenarioGenerator:
    assumptions: EconomicAssumptions
    risk: RiskSpec
    seed: int
    mean_policy: str="retain_geometric"
    def __post_init__(self):
        if type(self.seed) is not int or not 0<=self.seed<2**64: raise ValueError('seed must be uint64')
        if not isinstance(self.assumptions,EconomicAssumptions) or not isinstance(self.risk,RiskSpec): raise ValueError('typed assumptions/risk required')
        calibrate(self.assumptions,self.risk,mean_policy=self.mean_policy)
    @property
    def manifest(self):
        return {'version':VERSION,'seed':self.seed,'risk_digest':self.risk.fingerprint,'assumption_digest':self.assumptions.digest,'factor_order':FACTORS,'rng':'python Random(MT19937), gauss; SHA256 seed per path','rounding':'12 decimal places, half-even','salary_business_discount':'constant baseline','statutory_indexation':'not changed by this generator','mean_policy':self.mean_policy,'distribution_policy':'fixed opening-value yields; no clipping or resampling','risk_status':self.risk.status}
    @property
    def fingerprint(self): return digest(self.manifest)
    def path(self,path_id:int,end_year:int):
        if type(path_id) is not int or not 0<=path_id<2**64: raise ValueError('path ID must be uint64')
        if type(end_year) is not int or not 2026<=end_year<=2199: raise ValueError('end year outside supported domain')
        a=self.assumptions; c=calibrate(a,self.risk,mean_policy=self.mean_policy)
        rng=Random(int.from_bytes(sha256(f'{VERSION}:{self.seed}:{path_id}'.encode()).digest(),'big'))
        rows=[]
        with localcontext(CTX):
            for year in range(2026,end_year+1):
                z=tuple(rng.gauss(0.,1.) for _ in FACTORS)
                values=[]
                for i,k in enumerate(FACTORS):
                    if c.log_sigmas[i]==0:
                        r=getattr(a.returns,k) if k in ASSETS else a.inflation
                        if self.mean_policy=='restore_equity_margin' and k in ASSETS[2:]: r+=D('.005')
                    else:
                        shock=sum(c.cholesky[i][j]*z[j] for j in range(i+1))
                        r=D(str(expm1(c.log_means[i]+c.log_sigmas[i]*shock))).quantize(QUANT)
                    if r<=-1: raise ValueError(f'path {path_id} year {year}: precision/return domain failure')
                    values.append(r)
                rows.append(EconomicYear(year,AssetReturns(*values[:-1]),values[-1],a.salary_growth,a.business_growth,a.discount_rate))
        return EconomicPath(a,tuple(rows),f'{VERSION}:{self.fingerprint}:{path_id}')
