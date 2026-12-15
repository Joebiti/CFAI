"""Phase 8C.1: equal-weight, fixed-strategy IID Monte Carlo risk summaries.
Financial failures are observations; unavailable paths are unknown, not zeros.
Money statistics describe available paths only unless coverage is complete.
"""
from dataclasses import dataclass
from decimal import Decimal as D, localcontext
from collections import Counter
from math import sqrt, log
from statistics import NormalDist
from typing import Mapping
from .projection import DECIMAL_CONTEXT
from .monte_carlo import PathBank

Z, ONE = D(0), D(1)
READY = frozenset(('feasible','financially_infeasible'))
UNKNOWN = frozenset(('generation_failure','coverage_failure','objective_not_ready'))
FIELDS = ('real_terminal_wealth','lifetime_tax_pv','retirement_funding_ratio',
          'lifetime_unmet_expenses_pv','retirement_shortfall_pv')

def _bool(v):
    if type(v) is bool: return v
    if v == 'True': return True
    if v == 'False': return False
    raise ValueError('explicit boolean required')

def _decimal(v):
    if isinstance(v,bool) or v is None or v == '': raise ValueError('numeric observation required')
    x=D(str(v))
    if not x.is_finite(): raise ValueError('nonfinite observation')
    return x

@dataclass(frozen=True)
class RiskObservation:
    path_id: int
    path_digest: str | None
    status: str
    retirement_fully_funded: bool | None
    values: tuple[D,...] | None
    first_retirement_shortfall_year: int | None = None
    code: str | None = None

    def __post_init__(self):
        if type(self.path_id) is not int or not 0<=self.path_id<2**64: raise ValueError('invalid path ID')
        if self.status not in READY|UNKNOWN: raise ValueError('invalid outcome status')
        if self.status=='generation_failure':
            if self.path_digest is not None: raise ValueError('generation failure cannot have path')
        elif not isinstance(self.path_digest,str) or not self.path_digest: raise ValueError('missing path digest')
        if self.status in READY:
            if type(self.retirement_fully_funded) is not bool or not isinstance(self.values,tuple) or len(self.values)!=len(FIELDS): raise ValueError('missing ready metrics')
            if any(not isinstance(v,D) or not v.is_finite() for v in self.values): raise ValueError('invalid metrics')
            if not Z<=self.values[2]<=ONE or min(self.values[3:])<Z: raise ValueError('invalid funding/shortfall metrics')
            if self.status=='feasible' and not self.retirement_fully_funded: raise ValueError('strict feasible path must fund retirement')
            if self.retirement_fully_funded:
                if self.first_retirement_shortfall_year is not None or self.values[2]!=ONE or self.values[4]!=Z: raise ValueError('inconsistent funded path')
            elif type(self.first_retirement_shortfall_year) is not int or not 2026<=self.first_retirement_shortfall_year<=2199: raise ValueError('missing shortfall year')
        elif self.values is not None or self.retirement_fully_funded is not None or self.first_retirement_shortfall_year is not None: raise ValueError('unavailable outcomes cannot supply scores')

    @property
    def ready(self): return self.status in READY

    @classmethod
    def from_record(cls,r:Mapping):
        pid=r['path_id']
        if type(pid) is str and pid.isdecimal(): pid=int(pid)
        status=r['status']; ready=_bool(r['objective_ready'])
        if ready!=(status in READY): raise ValueError('readiness/status mismatch')
        keys=(*FIELDS,'retirement_fully_funded','first_retirement_shortfall_year')
        if not ready and any(r[k] not in (None,'') for k in keys): raise ValueError('unavailable scores present')
        first=r['first_retirement_shortfall_year']
        if isinstance(first,str) and first.isdecimal(): first=int(first)
        return cls(pid,r['path_digest'] or None,status,_bool(r['retirement_fully_funded']) if ready else None,
                   tuple(_decimal(r[k]) for k in FIELDS) if ready else None,
                   None if first in (None,'') else first,r.get('code') or None)


def aligned(bank:PathBank, observations):
    """Require exactly one outcome per requested ID; verify economic identity."""
    if not isinstance(bank,PathBank): raise TypeError('PathBank required')
    byid={}
    for o in observations:
        if not isinstance(o,RiskObservation): raise TypeError('RiskObservation required')
        if o.path_id in byid: raise ValueError('duplicate outcome')
        byid[o.path_id]=o
    if set(byid)!={e.path_id for e in bank.entries}: raise ValueError('outcome coverage mismatch')
    result=[]
    for e in bank.entries:
        o=byid[e.path_id]
        if o.path_digest!=(e.path.digest if e.path else None): raise ValueError('path identity mismatch')
        if (e.path is None)!=(o.status=='generation_failure'): raise ValueError('generation status mismatch')
        if o.first_retirement_shortfall_year is not None and o.first_retirement_shortfall_year>bank.end_year: raise ValueError('shortfall outside bank')
        result.append(o)
    return tuple(result)


def wilson(k:int,n:int,confidence=.95):
    if type(k) is not int or type(n) is not int or not 0<=k<=n or n==0 or not 0<confidence<1: raise ValueError('invalid binomial inputs')
    z=NormalDist().inv_cdf((1+confidence)/2);p=k/n;d=1+z*z/n
    center=(p+z*z/(2*n))/d;half=z*sqrt(p*(1-p)/n+z*z/(4*n*n))/d
    return (0.0 if k==0 else max(0.,center-half),1.0 if k==n else min(1.,center+half))


def probability(successes:int, failures:int, unavailable:int, confidence=.95):
    """Unknown outcomes bound the empirical event rate. Wilson endpoint envelope
    is an approximate model-conditional interval, not parameter uncertainty.
    """
    if any(type(x) is not int or x<0 for x in (successes,failures,unavailable)): raise ValueError('invalid counts')
    n=successes+failures+unavailable
    if n==0: raise ValueError('empty sample')
    lo=successes/n;hi=(successes+unavailable)/n
    return dict(successes=successes,failures=failures,unavailable=unavailable,requested=n,
                lower=lo,upper=hi,point=lo if not unavailable else None,
                available_rate=successes/(successes+failures) if successes+failures else None,
                confidence=confidence,wilson_lower=wilson(successes,n,confidence)[0],
                wilson_upper=wilson(successes+unavailable,n,confidence)[1],
                monte_carlo_se=sqrt(lo*(1-lo)/n) if not unavailable else None)


def quantile(values,p):
    """Empirical inverse CDF (nearest rank); p=0 returns the minimum."""
    a=sorted(_decimal(v) for v in values);p=_decimal(p)
    if not a or not Z<=p<=ONE: raise ValueError('invalid quantile')
    from decimal import ROUND_CEILING
    return a[max(0,int((p*len(a)).to_integral_value(rounding=ROUND_CEILING))-1)]


def tail_mean(values, mass=D('.05'), *, upper=False):
    """Integrated empirical quantile: fractional weight at the boundary.
    Unlike mean of observations <= VaR, handles ties and noninteger N*mass.
    """
    a=sorted((_decimal(v) for v in values),reverse=upper);q=_decimal(mass)
    if not a or not Z<q<=ONE: raise ValueError('invalid tail mass')
    with localcontext(DECIMAL_CONTEXT):
        k=q*len(a);i=int(k);frac=k-i
        return (sum(a[:i],Z)+(frac*a[i] if frac else Z))/k


def distribution(values, *, tail='lower'):
    a=tuple(values)
    if not a: return None
    with localcontext(DECIMAL_CONTEXT):
        a=tuple(_decimal(v) for v in a);n=len(a);m=sum(a,Z)/n
        return dict(n=n,mean=m,minimum=min(a),p05=quantile(a,D('.05')),p25=quantile(a,D('.25')),
                    median=quantile(a,D('.5')),p75=quantile(a,D('.75')),p95=quantile(a,D('.95')),maximum=max(a),
                    sample_sd=(sum(((v-m)**2 for v in a),Z)/(n-1)).sqrt() if n>1 else None,
                    tail_direction=tail,tail_mass=D('.05'),tail_mean=tail_mean(a,upper=tail=='upper'))


def summarize(bank, observations, confidence=.95, *, iid=False):
    if type(iid) is not bool: raise ValueError('explicit IID assumption required')
    rr=aligned(bank,observations);ready=[o for o in rr if o.ready];n=len(rr);u=n-len(ready)
    funded=sum(o.retirement_fully_funded for o in ready);feasible=sum(o.status=='feasible' for o in ready)
    d={k:distribution((o.values[i] for o in ready),tail='lower' if i in (0,2) else 'upper') for i,k in enumerate(FIELDS)}
    loss=[-o.values[0] for o in ready]
    def estimate(k):
        p=probability(k,len(ready)-k,u,confidence)
        if not iid:
            for key in ('confidence','wilson_lower','wilson_upper','monte_carlo_se'): p[key]=None
        return p
    with localcontext(DECIMAL_CONTEXT):
        return dict(bank_digest=bank.fingerprint,iid_sampling_assumed=iid,requested=n,available=len(ready),unavailable=u,
                    statuses=dict(Counter(o.status for o in rr)),unavailable_reasons=dict(Counter(f'{o.status}:{o.code or "unspecified"}' for o in rr if not o.ready)),
                    retirement_success=estimate(funded),strict_success=estimate(feasible),
                    distribution_scope='available_paths_only' if u else 'all_requested_paths',distributions=d,
                    terminal_loss_var95=quantile(loss,D('.95')) if loss else None,
                    terminal_loss_es95=tail_mean(loss,upper=True) if loss else None,
                    tail_effective_count=D('.05')*len(ready),
                    first_retirement_shortfall_counts=dict(sorted(Counter(o.first_retirement_shortfall_year for o in ready if o.first_retirement_shortfall_year is not None).items())))


def paired(bank,left,right,confidence=.95, *, iid=False):
    """B minus A. Unknown binary endpoints get sharp pathwise bounds.
    Hoeffding envelope uses independent paths and bounded differences [-1,1].
    Continuous differences are conditional on complete pairs; no imputation.
    """
    if type(iid) is not bool: raise ValueError('explicit IID assumption required')
    a=aligned(bank,left);b=aligned(bank,right);n=len(a)
    if not 0<confidence<1: raise ValueError('invalid confidence')
    def event(attr):
        def v(o): return (int(o.retirement_fully_funded) if attr=='retirement' else int(o.status=='feasible')) if o.ready else None
        lo=hi=0;counts=Counter()
        for x,y in zip(a,b):
            l,r=v(x),v(y);counts[f'{l}->{r}']+=1
            lo+=(r if r is not None else 0)-(l if l is not None else 1)
            hi+=(r if r is not None else 1)-(l if l is not None else 0)
        missing=sum(not(x.ready and y.ready) for x,y in zip(a,b))
        radius=sqrt(2*log(2/(1-confidence))/n)
        return dict(transitions=dict(counts),lower=lo/n,upper=hi/n,point=lo/n if not missing else None,
                    confidence=confidence if iid else None,hoeffding_lower=max(-1.,lo/n-radius) if iid else None,hoeffding_upper=min(1.,hi/n+radius) if iid else None)
    complete=[(x,y) for x,y in zip(a,b) if x.ready and y.ready]
    with localcontext(DECIMAL_CONTEXT):
        return dict(bank_digest=bank.fingerprint,iid_sampling_assumed=iid,requested=n,complete_pairs=len(complete),unavailable_pairs=n-len(complete),
                    retirement_success_delta=event('retirement'),strict_success_delta=event('strict'),
                    distribution_scope='complete_pairs_only' if len(complete)!=n else 'all_requested_pairs',
                    differences={k:distribution((y.values[i]-x.values[i] for x,y in complete),tail='lower' if i in (0,2) else 'upper') for i,k in enumerate(FIELDS)})
