"""Reproducible common household scenario banks; calibrated research pilot only.
Baseline financial factors retain their exact original lognormal moments.
Supplemental latent shocks use the short annual shrinkage panel, conditional on
whitened baseline shocks. No strategy-conditioned resampling or future quotes.
"""
from dataclasses import dataclass,asdict,replace
from decimal import Decimal as D
from hashlib import sha256
from pathlib import Path
import json,math
import numpy as np
from pydantic import Field,model_validator
from cfai.economics import AssetReturns,EconomicYear,EconomicPath,ASSETS
from cfai.scenarios import RiskSpec,calibrate,FACTORS
from cfai.projection import _hash
from .release_a import BASE_ASSETS,EXTRA,RISK_FILE,ROOT,Z,ONE,GICTerms
from .preferences import Contract,capacity,REGISTRY
from .financing_b import YearConditions
from .registered_gic_b1 import ReadinessPlan
from .calibration_b1 import forward_anchor

VERSION='cfai2_b1_joint_pilot_v1'
Q=D('.000000000001')
def dec(x):return D(str(float(x))).quantize(Q)
def bounded(x,lo,hi):return max(lo,min(hi,x))
def log_sd(g,sd):
    r=(sd/(1+g))**2
    return math.sqrt(math.log1p(2*r/(1+math.sqrt(1+4*r))))

class PilotAssumptions(Contract):
    # Explicit assumptions for uncertainty not inferable from market data.
    # No default personal transition probability inferred from unemployment rates.
    income_event_probability:D=Field(ge=0,le=1)
    income_fraction_if_event:D=Field(ge=0,le=1)
    property_idiosyncratic_volatility:D=Field(ge=0,le=1)
    extra_vacancy_probability:D=Field(ge=0,le=1)
    extra_vacancy_fraction:D=Field(ge=0,le=1)
    repair_probability:D=Field(ge=0,le=1)
    repair_cost:D=Field(ge=0,allow_inf_nan=False)
    rental_forward_appreciation:D=Field(gt=-1,le=1)
    extra_forward_overrides:dict[str,D]=Field(default_factory=dict)
    property_market:str='ONTARIO'
    source:str=Field(min_length=1)
    @model_validator(mode='after')
    def check(self):
        if self.property_market!='ONTARIO':raise ValueError('only Ontario systematic factor in B.1 joint panel')
        if not all(v.is_finite() for v in (self.income_event_probability,self.income_fraction_if_event,self.property_idiosyncratic_volatility,self.extra_vacancy_probability,self.extra_vacancy_fraction,self.repair_probability,self.repair_cost,self.rental_forward_appreciation)):raise ValueError('finite pilot assumptions required')
        if set(self.extra_forward_overrides)-set(EXTRA) or any(not v.is_finite() or not -1<v<=1 for v in self.extra_forward_overrides.values()):raise ValueError('invalid extra forward override')
        if self.repair_cost!=self.repair_cost.quantize(D('.01')):raise ValueError('repair cost must be cents')
        return self

@dataclass(frozen=True)
class YearRisk:
    year:int
    extra_returns:tuple[tuple[str,D],...]
    prime_opening:D
    mortgage_market_quote:D
    gic_rates:tuple[tuple[int,D],...]
    home_return:D
    rental_return:D
    vacancy_delta:D
    repair_cost_real:D
    income_fraction:D

@dataclass(frozen=True)
class HouseholdScenario:
    id:int
    path:EconomicPath
    years:tuple[YearRisk,...]
    @property
    def digest(self):return _hash(dict(id=self.id,path=self.path.digest,years=[asdict(y) for y in self.years]))

@dataclass(frozen=True)
class Bank:
    seed:int
    label:str
    manifest:dict
    paths:tuple[HouseholdScenario,...]
    @property
    def digest(self):return _hash(dict(seed=self.seed,label=self.label,manifest=self.manifest,paths=[p.digest for p in self.paths]))


def build_bank(q,spec:PilotAssumptions,*,seed:int,paths:int,label:str):
    if type(seed) is not int or not 0<=seed<2**64 or type(paths) is not int or not 1<=paths<=100000 or not label:raise ValueError('explicit bank seed, label and count required')
    audit=json.loads((ROOT/'release_b1_evidence/source_audit.json').read_text());joint=audit['joint_annual'];columns=joint['columns'];corr=np.asarray(joint['correlation']);sd=dict(zip(columns,joint['sample_sd']))
    order=[next(k for k in BASE_ASSETS if REGISTRY[k].factor==factor) for factor in ASSETS]+['inflation']+list(EXTRA)+['HPI_ONTARIO','prime_innovation'];idx=[columns.index(k) for k in order];corr=corr[np.ix_(idx,idx)];L=np.linalg.cholesky(corr);L0=np.linalg.cholesky(corr[:7,:7]);base=calibrate(q.retirement.source.economic_path.assumptions,RiskSpec.from_mapping(json.loads(RISK_FILE.read_text())))
    baseL=np.linalg.cholesky(np.array(base.log_correlation));a=q.retirement.source.economic_path.assumptions
    # Historical supplemental proxy standard deviations from annual returns, not
    # extrapolated expected returns. Forward assumptions anchored separately.
    anchors=forward_anchor(q);anchors.update(spec.extra_forward_overrides);ar=audit['prime_ar1'];rates=np.genfromtxt(ROOT/'release_b1_evidence/boc_year_end_rates.csv',delimiter=',',names=True);last=rates[-1];p0=ar['opening_rate'];mort_spread=float(last['V80691335'])-p0;gic_spreads={t:float(last[k])-p0 for t,k in ((1,'V80691339'),(3,'V80691340'),(5,'V80691341'))}
    import csv
    vv=[float(r['VALUE'])/100 for r in csv.DictReader((ROOT/'release_b1_evidence/ottawa_vacancy.csv').open()) if r['GEO']=='Ottawa-Gatineau, Ontario part, Ontario/Quebec' and 2006<=int(r['REF_DATE'])<=2025 and r['VALUE']]
    vac_sd=float(np.std(vv,ddof=1));property_sd=audit['property']['ONTARIO']['annual_volatility'];home=q.retirement.source.client_profile.residence;home_g=float(home.annual_appreciation) if home else float(spec.rental_forward_appreciation)
    if home_g<=-1:raise ValueError('home appreciation must exceed -100%')
    result=[]
    for i in range(paths):
        # Independent deterministic per-path streams; prefix stable with larger banks.
        digest=sha256(f'{VERSION}:{seed}:{label}:{i}'.encode()).digest();rng=np.random.default_rng(int.from_bytes(digest[:16],'big'));prime=p0;econ=[];risks=[]
        for y in range(2026,q.retirement.last_year+1):
            z=L@rng.standard_normal(len(order));white=np.linalg.solve(L0,z[:7]);zbase=baseL@white
            values=np.expm1(np.asarray(base.log_means)+np.asarray(base.log_sigmas)*zbase)
            econ.append(EconomicYear(y,AssetReturns(*[dec(x) for x in values[:6]]),dec(values[6]),a.salary_growth,a.business_growth,a.discount_rate))
            extra=tuple((k,dec(math.expm1(math.log1p(float(anchors[k]))+log_sd(float(anchors[k]),sd[k])*z[order.index(k)]))) for k in EXTRA)
            systematic=z[order.index('HPI_ONTARIO')];idio=float(spec.property_idiosyncratic_volatility)
            hret=bounded(math.expm1(math.log1p(home_g)+log_sd(home_g,property_sd)*systematic),-1,1)
            rg=float(spec.rental_forward_appreciation);rret=bounded(math.expm1(math.log1p(rg)+log_sd(rg,property_sd)*systematic+idio*rng.standard_normal()),-1,1)
            # Property-specific vacancy and repair events are explicit assumptions.
            vac_delta=vac_sd*rng.standard_normal()+ (float(spec.extra_vacancy_fraction) if rng.random()<float(spec.extra_vacancy_probability) else 0.)
            repair=spec.repair_cost if rng.random()<float(spec.repair_probability) else Z
            income=spec.income_fraction_if_event if rng.random()<float(spec.income_event_probability) else ONE
            risks.append(YearRisk(y,extra,dec(prime),dec(bounded(prime+mort_spread,0,.25)),tuple((t,dec(bounded(prime+s,0,.25))) for t,s in sorted(gic_spreads.items())),dec(hret),dec(rret),dec(vac_delta),repair,income))
            # Current-year innovation affects next year's opening quote only.
            prime=bounded(ar['intercept']+ar['phi']*prime+ar['innovation_sd']*z[order.index('prime_innovation')],0,.25)
        path=EconomicPath(a,tuple(econ),f'{VERSION}:{seed}:{label}:{i}');result.append(HouseholdScenario(i,path,tuple(risks)))
    manifest=dict(version=VERSION,client_profile_digest=_hash(q.retirement.source.client_profile.model_dump(mode='json')),retirement_age=q.retirement.retirement_age,source_audit_sha256=sha256((ROOT/'release_b1_evidence/source_audit.json').read_bytes()).hexdigest(),risk_source=RiskSpec.from_mapping(json.loads(RISK_FILE.read_text())).fingerprint,spec=spec.model_dump(mode='json'),forward_anchors=anchors,baseline_covariance='original exact lognormal moments',supplemental_dependence='14 annual observations; standardized shrinkage latent proxy; baseline whiten/recolor',property_sd=property_sd,vacancy_market_sd=vac_sd,rate_floor=0,rate_cap=.25,property_upper_return_cap=1,prime_ar1=ar,rate_convention='opening prime, mortgage/GIC spread held at Dec 2025; no redraw; existing contracts fixed',income_convention='opening-year temporary disruption known in affordability screen; no permanent growth or job hazard inferred',calibration_status='research_pilot_not_final')
    return Bank(seed,label,manifest,tuple(result))


def apply_scenario(q,plan:ReadinessPlan,scenario:HouseholdScenario):
    """Map common exogenous scenario to policy-specific contracts. Scenario owns
    all future rates; strategy chooses term, amount and timing, never market quotes.
    The initial fixed contract is supplied by the case, not altered after purchase.
    """
    p=q.retirement.source.client_profile;pref=q.preferences;f=plan.financing
    conditions={};gterms={};rterms={};income={};extra={}
    prime0=scenario.years[0].prime_opening;market0=scenario.years[0].mortgage_market_quote
    for yr in scenario.years:
        y=yr.year;kw={};income[y]=yr.income_fraction;extra[y]={k:v for k,v in yr.extra_returns if k in plan.extra_assets}
        if p.residence:kw['home_appreciation']=yr.home_return
        if f.credit:kw['credit_rate']=bounded(pref.secured_credit.annual_rate+yr.prime_opening-prime0,Z,D('.25'))
        if f.rental:
            t=pref.property_opportunity;change=yr.mortgage_market_quote-market0
            kw.update(mortgage_quote=bounded(t.annual_mortgage_rate+change,Z,D('.25')),renewal_rate=bounded(f.rental.renewal_rate+change,Z,D('.25')),rental_appreciation=yr.rental_return,vacancy=bounded(t.annual_vacancy+yr.vacancy_delta,Z,ONE),extra_current_maintenance=scenario.path.nominal(yr.repair_cost_real,y))
        if kw:conditions[y]=YearConditions(**kw)
        quotes=dict(yr.gic_rates);t=plan.gic_terms_by_year.get(y,plan.gic_terms)
        if t:gterms[y]=GICTerms(term_years=t.term_years,annual_rate=quotes[t.term_years],source='B.1 common opening quote scenario; existing contracts untouched')
        t=plan.registered_gics.terms_by_year.get(y,plan.registered_gics.terms)
        if t:rterms[y]=GICTerms(term_years=t.term_years,annual_rate=quotes[t.term_years],source='B.1 common opening quote scenario; existing contracts untouched')
    newplan=plan.model_copy(update={'financing':f.model_copy(update={'conditions':conditions}),'gic_terms_by_year':gterms,'registered_gics':plan.registered_gics.model_copy(update={'terms_by_year':rterms})})
    r=q.retirement;newq=q.model_copy(update={'retirement':r.model_copy(update={'source':r.source.model_copy(update={'economic_path':scenario.path})})})
    return newq,newplan,income,extra if plan.extra_assets else None
