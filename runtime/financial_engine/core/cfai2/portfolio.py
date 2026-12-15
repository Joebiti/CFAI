"""Phase 3 portfolio candidates; pre-tax, one-year, research only.
These portfolios are inputs for future household simulation, not optimized financial plans.
"""
from dataclasses import dataclass, asdict
from decimal import Decimal as D
from math import exp, log1p, sqrt
from typing import Literal
import numpy as np
from scipy.optimize import minimize, linprog
from pydantic import Field, model_validator
from cfai.economics import ASSETS
from cfai.scenarios import RiskSpec, calibrate
from cfai.projection import _hash
from .preferences import Contract, InvestmentRequest, REGISTRY, BASE_ASSETS, FINANCIAL, eligibility, capacity

class AssetCalibration(Contract):
    opportunity_id:str
    geometric_return:float=Field(gt=-1,le=1,allow_inf_nan=False)
    volatility:float=Field(ge=0,le=1,allow_inf_nan=False)
    distribution_yield:float=Field(ge=0,le=1,allow_inf_nan=False)
    source:str=Field(min_length=1)
    source_date:str=Field(min_length=1)
    @model_validator(mode='after')
    def known(self):
        if self.opportunity_id not in FINANCIAL:raise ValueError('financial asset ID required')
        return self

class Calibration(Contract):
    schema_version:Literal['cfai2.calibration.1']='cfai2.calibration.1'
    currency:Literal['CAD']='CAD'
    frequency:Literal['annual']='annual'
    return_basis:Literal['nominal_geometric_before_fees']='nominal_geometric_before_fees'
    status:Literal['source_linked_unverified','provisional','user_supplied_unverified','synthetic_test']
    correlation_source:str=Field(min_length=1)
    assets:tuple[AssetCalibration,...]
    correlation:tuple[tuple[float,...],...]
    @model_validator(mode='after')
    def matrix(self):
        n=len(self.assets);c=np.asarray(self.correlation,dtype=float)
        if not n or len({x.opportunity_id for x in self.assets})!=n or c.shape!=(n,n) or not np.isfinite(c).all() or np.max(np.abs(c))>1 or not np.allclose(c,c.T,atol=1e-12,rtol=0) or not np.allclose(np.diag(c),1,atol=1e-12,rtol=0):raise ValueError('invalid correlation dimensions, symmetry or diagonal')
        if np.linalg.eigvalsh(c).min()<-1e-10:raise ValueError('non-PSD correlation matrix')
        for i,a in enumerate(self.assets):
            if a.volatility==0 and np.any(np.abs(np.delete(c[i],i))>1e-12):raise ValueError('zero volatility requires zero off-diagonal correlations')
        self.moments() # reject unrealizable lognormal target correlations
        return self
    @property
    def ids(self):return tuple(a.opportunity_id for a in self.assets)
    @property
    def digest(self):return _hash(self.model_dump(mode='json'))
    def moments(self):
        # Exact moment conversion consistent with legacy retain_geometric policy.
        g=np.array([a.geometric_return for a in self.assets]);s=np.array([a.volatility for a in self.assets]);m=np.log1p(g)
        ratio=(s/(1+g))**2
        v=np.log1p(2*ratio/(1+np.sqrt(1+4*ratio)))
        gross=np.exp(m+v/2);cov=np.outer(s,s)*np.asarray(self.correlation)
        arg=cov/np.outer(gross,gross)
        if np.any(arg<=-1):raise ValueError('infeasible lognormal covariance')
        logcov=np.log1p(arg)
        if np.linalg.eigvalsh(logcov).min()<-1e-10:raise ValueError('infeasible lognormal covariance matrix')
        return gross-1,cov,m,logcov
    def samples(self,n=1024,seed=3373):
        if type(n) is not int or not 20<=n<=100000 or type(seed) is not int or not 0<=seed<2**64:raise ValueError('invalid sample count or seed')
        _,_,m,c=self.moments()
        # Common samples for every portfolio in one comparison. Singular PSD allowed.
        return np.expm1(np.random.default_rng(seed).multivariate_normal(m,c,size=n,check_valid='raise'))


def baseline_calibration(q:InvestmentRequest,risk:RiskSpec):
    a=q.retirement.source.economic_path.assumptions
    original=calibrate(a,risk,mean_policy='retain_geometric')
    indices=[ASSETS.index(REGISTRY[k].factor) for k in BASE_ASSETS]
    rows=[]
    for k,i in zip(BASE_ASSETS,indices):
        factor=ASSETS[i];y=a.cash_yield if factor=='short_term' else getattr(a.yields,factor)
        rows.append(AssetCalibration(opportunity_id=k,geometric_return=float(getattr(a.returns,factor)),volatility=float(risk.volatility[i]),distribution_yield=float(y),source=a.source+'; '+risk.source,source_date=a.label+'; historical window as recorded in risk source'))
    c=Calibration(status=risk.status,correlation_source=risk.source,assets=tuple(rows),correlation=tuple(tuple(float(risk.correlation[i][j]) for j in indices) for i in indices))
    if not np.allclose(c.moments()[0],np.asarray(original.arithmetic_means)[indices],atol=1e-12,rtol=0):raise ArithmeticError('legacy arithmetic mean mismatch')
    return c

@dataclass(frozen=True)
class Portfolio:
    name:str
    weights:dict[str,float]
    expected_return:float
    volatility:float
    distribution_yield:float
    equity_like_weight:float
    var95_loss:float
    cvar95_loss:float
    probability_negative_return:float
    risk_factors:tuple[str,...]


def empirical_tail(loss,alpha=.95):
    a=np.sort(np.asarray(loss,dtype=float))[::-1]
    if a.ndim!=1 or not len(a) or not np.isfinite(a).all() or not 0<alpha<1:raise ValueError('invalid losses or confidence')
    mass=(1-alpha)*len(a);k=int(np.floor(mass));fraction=mass-k
    return float((a[:k].sum()+(fraction*a[k] if k<len(a) else 0))/mass)

class Builder:
    def __init__(self,q:InvestmentRequest,c:Calibration,*,n=1024,seed=3373):
        if not q.preferences.confirmed:raise ValueError('confirm investment preferences first')
        if q.preferences.investment_style=='active':raise ValueError('active security selection is unsupported; choose passive or no preference')
        self.q=q;self.cal=c;self.n=n;self.seed=seed
        e=eligibility(q,c.ids)['opportunities']
        self.ids=tuple(k for k in c.ids if e[k]['status']=='explore')
        if not self.ids:raise ValueError('no eligible calibrated financial assets')
        ix=[c.ids.index(k) for k in self.ids]
        mu,cov,_,_=c.moments();self.mu=mu[ix];self.cov=cov[np.ix_(ix,ix)];self.yields=np.array([c.assets[i].distribution_yield for i in ix]);self.returns=c.samples(n,seed)[:,ix]
        self.equity=np.array([float(REGISTRY[k].equity_like) for k in self.ids]);self.cap=float(capacity(q)['maximum_equity_like_weight']);self.k=len(ix)
        self.ones=np.ones(self.k);self.single=float(capacity(q)['maximum_single_equity_like_weight']);self.bounds=[(0,self.single if eq else 1) for eq in self.equity]
        self.evaluation_seed=(seed+1)%(2**64);self.evaluation_returns=c.samples(n,self.evaluation_seed)[:,ix]
        self.start=self.linear(np.zeros(self.k))
    def check(self,w,target=None):
        w=np.asarray(w,dtype=float)
        if w.shape!=(self.k,) or not np.isfinite(w).all() or min(w)<-1e-7 or any(v>bound[1]+1e-7 for v,bound in zip(w,self.bounds)) or abs(w.sum()-1)>1e-7 or self.equity@w>self.cap+1e-7 or (target is not None and self.mu@w<target-1e-7):raise ArithmeticError('solver returned infeasible portfolio')
        # Remove numerical dust only; recheck all constraints after normalization.
        w=np.maximum(w,0);w[w<1e-10]=0;w=w/w.sum()
        if any(v>bound[1]+1e-7 for v,bound in zip(w,self.bounds)) or self.equity@w>self.cap+1e-7 or (target is not None and self.mu@w<target-1e-7):raise ArithmeticError('normalized portfolio infeasible')
        return w
    def linear(self,objective):
        r=linprog(objective,A_ub=self.equity[None,:],b_ub=[self.cap],A_eq=self.ones[None,:],b_eq=[1],bounds=self.bounds,method='highs')
        if not r.success:raise ValueError('portfolio constraints infeasible: '+r.message)
        return self.check(r.x)
    def min_variance(self,target=None):
        cons=[{'type':'eq','fun':lambda w:w.sum()-1,'jac':lambda w:self.ones},{'type':'ineq','fun':lambda w:self.cap-self.equity@w,'jac':lambda w:-self.equity}]
        start=self.start
        if target is not None:
            start=self.linear(-self.mu)
            if self.mu@start<target-1e-8:raise ValueError('unreachable target return')
            cons.append({'type':'ineq','fun':lambda w:self.mu@w-target,'jac':lambda w:self.mu})
        r=minimize(lambda w:w@self.cov@w,start,jac=lambda w:2*self.cov@w,bounds=self.bounds,constraints=cons,method='SLSQP',options={'ftol':1e-12,'maxiter':1000})
        if not r.success:raise ArithmeticError('SLSQP failed: '+r.message)
        return self.check(r.x,target)
    def min_cvar(self,alpha=.95):
        # Rockafellar-Uryasev LP: loss=-R w, free VaR variable, positive excess.
        from scipy.sparse import csr_matrix, hstack, vstack, eye
        if not 0<alpha<1:raise ValueError('invalid confidence')
        n,k=self.returns.shape
        cost=np.r_[np.zeros(k),1,np.full(n,1/((1-alpha)*n))]
        ub=hstack([csr_matrix(-self.returns),csr_matrix(-np.ones((n,1))),-eye(n,format='csr')],format='csr')
        cap=csr_matrix(np.r_[self.equity,0,np.zeros(n)][None,:]);eq=csr_matrix(np.r_[self.ones,0,np.zeros(n)][None,:])
        r=linprog(cost,A_ub=vstack([ub,cap]),b_ub=np.r_[np.zeros(n),self.cap],A_eq=eq,b_eq=[1],bounds=self.bounds+[(None,None)]+[(0,None)]*n,method='highs')
        if not r.success:raise ArithmeticError('CVaR LP failed: '+r.message)
        w=self.check(r.x[:k])
        if abs(empirical_tail(-self.returns@w,alpha)-r.fun)>1e-6:raise ArithmeticError('CVaR solver objective mismatch')
        return w
    def report(self,name,w):
        w=self.check(w);r=self.evaluation_returns@w;loss=-r
        weights={k:float(v) for k,v in zip(self.ids,w)}
        return Portfolio(name,weights,float(self.mu@w),sqrt(max(0,float(w@self.cov@w))),float(self.yields@w),float(self.equity@w),float(np.quantile(loss,.95,method='inverted_cdf')),empirical_tail(loss),float(np.mean(r<0)),tuple(sorted({f for k,v in weights.items() if v>1e-9 for f in REGISTRY[k].risk_factors})))
    def candidates(self,frontier_points=5):
        if type(frontier_points) is not int or not 2<=frontier_points<=50:raise ValueError('frontier points must be 2–50')
        lo=self.min_variance();hi=self.linear(-self.mu)
        raw=[('minimum_variance',lo),('maximum_growth',hi),('maximum_distribution_yield',self.linear(-self.yields)),('minimum_cvar',self.min_cvar())]
        for i,t in enumerate(np.linspace(self.mu@lo,self.mu@hi,frontier_points)[1:-1],1):raw.append((f'frontier_{i}',self.min_variance(float(t))))
        result=[];aliases={}
        for name,w in raw:
            same=next((p.name for p in result if np.allclose(w,list(p.weights.values()),atol=1e-6,rtol=0)),None)
            if same:aliases[name]=same
            else:result.append(self.report(name,w))
        return dict(version='cfai2.portfolio.1',scope='one_year_nominal_pre_tax_before_fees_research_candidates_not_household_risk',calibration_digest=self.cal.digest,calibration_status=self.cal.status,construction_seed=self.seed,evaluation_seed=self.evaluation_seed,scenario_count_per_bank=self.n,eligible_assets=self.ids,maximum_equity_like_weight=self.cap,maximum_single_equity_like_weight=self.single,candidates=[asdict(x) for x in result],aliases=aliases,asset_risk=[dict(opportunity_id=k,geometric_return=a.geometric_return,arithmetic_return=float(self.mu[i]),volatility=a.volatility,distribution_yield=a.distribution_yield,var95_loss=float(np.quantile(-self.evaluation_returns[:,i],.95,method='inverted_cdf')),cvar95_loss=empirical_tail(-self.evaluation_returns[:,i]),risk_factors=REGISTRY[k].risk_factors) for i,k in enumerate(self.ids) for a in [self.cal.assets[self.cal.ids.index(k)]]])
