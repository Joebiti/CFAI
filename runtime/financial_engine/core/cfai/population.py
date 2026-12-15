"""Phase 6A: deterministic, stratified synthetic research cohort.

No inferred joint distribution, no survey representativeness claim. Quantiles
and age medians are explicit inputs in 2026 CAD, not tax rules. All sample
attempts retain stable IDs and split assignments; no replacement of failures.
"""
from dataclasses import dataclass, replace
from decimal import Decimal as D, localcontext
from hashlib import sha256
import json
from statistics import NormalDist
from typing import Literal
from pydantic import Field, model_validator
from .models import Strict, Money, Rate, Debt, Residence, Mortgage, Strategy
from .intake import IntakeProfile, IntakeAccounts, Benefit
from .economics import EconomicAssumptions, EconomicPath, constant_path
from .ledger import cents
from .lifecycle import LifecycleContext
from .mortgage import monthly_payment
from .parameters import baseline
from .projection import ProjectionRequest, DECIMAL_CONTEXT, engine_fingerprint, _unique, _constant
from .research_readiness import ResearchPolicy, evaluate_research
Z=D(0); ONE=D(1)
FINANCIAL_RANK_FIELDS=('cash','registered','tfsa','taxable','consumer_debt','residence_value')

class Marginal(Strict):
    """Three conditional-positive quantile anchors and explicit zero mass.
    Linear interpolation of a bounded quantile function, not a fitted law.
    """
    low: Money
    median: Money
    high: Money
    zero_probability: Rate=Z
    basis: str=Field(min_length=1)
    @model_validator(mode='after')
    def ordered(self):
        if not self.low<=self.median<=self.high: raise ValueError('ordered quantile anchors required')
        if self.zero_probability<1 and self.low<=0: raise ValueError('positive-holder anchors must be positive')
        if self.zero_probability==1 and any((self.low,self.median,self.high)): raise ValueError('all-zero marginal must have zero anchors')
        return self
    def at(self,u):
        if not Z<=u<=ONE: raise ValueError('rank outside [0,1]')
        if u<self.zero_probability or self.zero_probability==1:return Z
        v=(u-self.zero_probability)/(1-self.zero_probability)
        return cents(self.low+(self.median-self.low)*2*v if v<=D('.5') else self.median+(self.high-self.median)*2*(v-D('.5')))

class AgeMedian(Strict):
    age: int=Field(ge=18,le=70)
    income_real: Money=Field(gt=0)

class Stratum(Strict):
    id: str=Field(pattern=r'^[A-Za-z0-9_-]+$')
    status: Literal['employee','self_employed','retired']
    age_min: int=Field(ge=18,le=95)
    age_max: int=Field(ge=18,le=95)
    income_factor: Marginal # dimensionless, anchors in decimal units
    cash: Marginal
    registered: Marginal # RRSP/RRIF combined; modeled allocation by status
    tfsa: Marginal
    taxable: Marginal
    consumer_debt: Marginal
    living_expenses: Marginal # no income tax, saving or debt service
    cpp_monthly: Marginal
    residence_value: Marginal
    mortgage_fraction: Rate
    fhsa_eligible_fraction: Rate
    mortgage_given_owner: Rate | None = None
    owner_living_expenses: Marginal | None = None
    renter_living_expenses: Marginal | None = None
    financial_rank_loadings: tuple[tuple[D,...],...] | None = None
    @model_validator(mode='after')
    def supported(self):
        if self.age_min>self.age_max: raise ValueError('unordered age bounds')
        if self.status=='retired':
            if self.age_min<67 or self.income_factor.zero_probability!=1 or self.fhsa_eligible_fraction:raise ValueError('retirees require age 67+, prior pension award, no working income/FHSA')
        elif self.age_max>59 or self.income_factor.zero_probability or self.income_factor.median!=1:raise ValueError('working cohort age <=59, positive median-normalized income factor')
        if self.cpp_monthly.high>D('1507.65'):raise ValueError('CPP fixed anchor above modeled maximum')
        if (self.owner_living_expenses is None) != (self.renter_living_expenses is None): raise ValueError('supply both tenure expense distributions')
        if self.financial_rank_loadings is not None:
            matrix=self.financial_rank_loadings; n=len(FINANCIAL_RANK_FIELDS)
            if len(matrix)!=n or any(len(row)!=n for row in matrix):raise ValueError('rank loadings dimensions')
            for i,row in enumerate(matrix):
                if any(not x.is_finite() for x in row) or row[i]<=0 or any(row[j] for j in range(i+1,n)) or abs(sum(x*x for x in row)-ONE)>D('0.000001'):raise ValueError('invalid lower-triangular rank loadings')
        if self.mortgage_fraction>=1:raise ValueError('mortgage fraction must be below one')
        return self

class PopulationConfig(Strict):
    schema_version: Literal['population-1']='population-1'
    label: str=Field(min_length=1)
    evidence_status: Literal['illustrative','source_linked_unverified']
    provenance: str=Field(min_length=1)
    seed: int=Field(ge=0,le=2**63-1)
    per_stratum: int=Field(ge=6,le=10000)
    employee_medians: tuple[AgeMedian,...]
    business_medians: tuple[AgeMedian,...]
    strata: tuple[Stratum,...]
    retirement_draw_max_real: Money
    @model_validator(mode='after')
    def valid(self):
        if not self.strata or len({s.id for s in self.strata})!=len(self.strata):raise ValueError('unique nonempty strata required')
        if self.per_stratum*len(self.strata)>100000:raise ValueError('population exceeds explicit limit')
        for curve in (self.employee_medians,self.business_medians):
            ages=[x.age for x in curve]
            if len(ages)<2 or ages!=sorted(set(ages)) or ages[0]!=18 or ages[-1]!=70:raise ValueError('median curves must span ages 18–70 in increasing order')
        return self
    @classmethod
    def from_json(cls,payload):
        json.loads(payload,object_pairs_hook=_unique,parse_constant=_constant)
        return cls.model_validate_json(payload)
    @property
    def digest(self):return _digest(self.model_dump(mode='json',exclude_none=True))


def _digest(obj):return sha256(json.dumps(obj,sort_keys=True,separators=(',',':'),default=str).encode()).hexdigest()

def median_at(curve,age):
    age=max(curve[0].age,min(curve[-1].age,age))
    for a,b in zip(curve,curve[1:]):
        if a.age<=age<=b.age:return a.income_real+(b.income_real-a.income_real)*D(age-a.age)/D(b.age-a.age)
    raise AssertionError('invalid curve')


def age_path(a: EconomicAssumptions,p: IntakeProfile,config:PopulationConfig):
    """Real cross-sectional age median ratios * nominal inflation, not a
    longitudinal earnings forecast. Do not change statutory wage indexation.
    """
    path=constant_path(a,p.birth_year+95,label='synthetic_age_median_income_'+config.digest[:12])
    if p.status=='retired':return path
    curve=config.employee_medians if p.status=='employee' else config.business_medians
    out=[]
    for y in path.years:
        age=y.year-p.birth_year
        growth=(median_at(curve,age+1)/median_at(curve,age))*(ONE+y.inflation)-ONE
        out.append(replace(y,**({'salary_growth':growth} if p.status=='employee' else {'business_growth':growth})))
    return EconomicPath(a,tuple(out),path.label)


def _ranks(config,s,field):
    # SHA ordering makes this design independent of global RNG state and iteration order.
    n=config.per_stratum
    permutation=sorted(range(n),key=lambda i:_digest([config.seed,s.id,field,i]))
    return tuple((D(k)+D('.5'))/D(n) for k in permutation)

def financial_rank_coupling(ranks,s):
    """Heuristic Gaussian rank coupling; preserves each marginal rank grid."""
    if s.financial_rank_loadings is None:return ranks
    fields=FINANCIAL_RANK_FIELDS; n=len(ranks[fields[0]])
    nd=NormalDist(); normals=[[nd.inv_cdf(float(ranks[f][i])) for f in fields] for i in range(n)]
    for j,f in enumerate(fields):
        score=[sum(float(s.financial_rank_loadings[j][k])*normals[i][k] for k in range(j+1)) for i in range(n)]
        order=sorted(range(n),key=lambda i:(score[i],i)); out=[Z]*n
        for k,i in enumerate(order):out[i]=(D(k)+D('.5'))/D(n)
        ranks[f]=tuple(out)
    return ranks

@dataclass(frozen=True)
class SyntheticClient:
    client_id: str
    stratum_id: str
    split: str
    request: ProjectionRequest
    policy: ResearchPolicy
    ranks: dict


def generate_population(config: PopulationConfig, assumptions: EconomicAssumptions):
    """Yield one fixed attempt per slot, no filtering or redrawing. Profile
    construction errors are programming/configuration failures, not outcomes.
    """
    with localcontext(DECIMAL_CONTEXT):
        yield from _generate(config,assumptions)


def _generate(config,a):
    policy=ResearchPolicy(no_noncapital_loss_history=True,excluded_benefits=('gis','gains','cwb','lift'),exclusion_reason='Restricted experimental population: GIS, GAINS, CWB and LIFT deliberately excluded; not eligibility adjudication.',retirement_draw_max_real=config.retirement_draw_max_real)
    index=a.parameter_provider(ontario_collision_policy='cap_empty_brackets').assumptions
    for s in config.strata:
        n=config.per_stratum
        fields=('age','income_factor','cash','registered','tfsa','taxable','consumer_debt','living_expenses','cpp_monthly','residence_value','fhsa','split','birth_month')
        if s.mortgage_given_owner is not None: fields=fields+('mortgage',)
        ranks=financial_rank_coupling({f:_ranks(config,s,f) for f in fields},s)
        # At least one calibration holdout and final test per stratum, even small pilots.
        ntest=max(1,n//5); nvalid=max(1,n//5)
        for i in range(n):
            r={f:ranks[f][i] for f in fields};v=lambda f:getattr(s,f).at(r[f])
            age=s.age_min+min(s.age_max-s.age_min,int(r['age']*(s.age_max-s.age_min+1)))
            month=1+int(r['birth_month']*12); birth=2026-age; retired=s.status=='retired'
            ident=f'{s.id}-{i+1:05d}'; split_rank=int(r['split']*n)
            split='test' if split_rank<ntest else 'validation' if split_rank<ntest+nvalid else 'train'
            curve=config.employee_medians if s.status=='employee' else config.business_medians
            income=Z if retired else cents(median_at(curve,age)*v('income_factor'))
            cash,registered,tfsa,taxable,debt,expenses,cpp,home=(v(k) for k in ('cash','registered','tfsa','taxable','consumer_debt','living_expenses','cpp_monthly','residence_value'))
            if s.owner_living_expenses is not None:
                expenses=(s.owner_living_expenses if home else s.renter_living_expenses).at(r['living_expenses'])
            # All opening RRSP room and TFSA room are explicit synthetic clean-history assumptions, not inferred from balances.
            rrsp=Z if retired else registered;rrif=registered if retired else Z
            accounts=IntakeAccounts(cash=cash,rrsp=rrsp,rrif=rrif,tfsa=tfsa,fhsa=Z,taxable=taxable,taxable_acb=cents(taxable*D('.8')),rrsp_room=Z if retired else D(10000),tfsa_room=D(7000),unused_rrsp_deductions=Z,tfsa_withdrawals_previous_year=Z,rrsp_excess_contributions=Z,rrif_open_year=(birth+65 if rrif else None))
            debts=(Debt(id='consumer',balance=debt,annual_rate=D('.08'),annual_payment=cents(debt*D('.25'))),) if debt else ()
            residence=None
            if home:
                principal=cents(home*s.mortgage_fraction) if s.mortgage_given_owner is None or r['mortgage']<s.mortgage_given_owner else Z; mortgage=None
                if principal:
                    months=180 if retired else 240; rate=D('.045')
                    mortgage=Mortgage(id='mortgage',balance=principal,annual_rate=rate,monthly_payment=monthly_payment(principal,rate,months),amortization_months=months,term_months=60,renewal_rate=rate,renewal_term_months=60,annual_extra_limit=cents(principal*D('.1')))
                residence=Residence(market_value=home,annual_appreciation=a.inflation,expenses_include_housing_costs=True,expenses_exclude_debt_payments=True,mortgage=mortgage)
            # The FHSA eligibility flag is a synthetic attestation only for selected renters.
            fhsa=not retired and not home and r['fhsa']<s.fhsa_eligible_fraction
            # All retirees have prior ordinary age-65 commencement and January anchors.
            sy,sm=(birth+65+(month==12),1 if month==12 else month+1)
            inactive=Benefit(receiving=False)
            cpp_b=Benefit(receiving=True,monthly_amount=cpp,start_year=sy,start_month=sm) if retired else inactive
            oas_band='oas_75' if age>75 else 'oas_65'
            # At calendar-year age 75, birthday is in the future in January (except unsupported Jan 1 convention); higher rate starts after birthday month.
            oas_b=Benefit(receiving=True,monthly_amount=D(baseline('retirement')[oas_band][0]),start_year=sy,start_month=sm) if retired else inactive
            essential=cents(expenses*D('.8'))
            p=IntakeProfile(client_id=ident,birth_year=birth,birth_month=month,status=s.status,marital_status='single',dependants=0,employment_income=income if s.status=='employee' else Z,business_net_income=income if s.status=='self_employed' else Z,annual_essential_expenses=essential,annual_discretionary_expenses=expenses-essential,retirement_expenses=cents(expenses*D('.9')),cash_reserve=cents(essential/4),accounts=accounts,debts=debts,residence=residence,cpp_monthly_at_65=cpp,oas_residency_years=min(40,age-18),employer_pension_annual=Z,fhsa_eligible=fhsa,retirement_age_min=65 if retired else 60,retirement_age_max=65 if retired else 70,cpp=cpp_b,oas=oas_b,gis=inactive,tuition_carryforward_federal=Z,capital_loss_carryforward=Z)
            strategy=Strategy(retirement_age=65,cpp_age=65,oas_age=65,rrsp_share=Z if retired else D('.5'),tfsa_share=ONE if retired else D('.5'),fhsa_share=Z,equity_working=D('.6'),equity_retired=D('.4'),withdrawal_policy='taxable_first')
            q=ProjectionRequest(client_profile=p,strategy=strategy,economic_path=age_path(a,p,config),financial_parameters=index,context=LifecycleContext(True,True,'exclude',ordinary_cpp_projection=True,observed_full_oas_confirmed=retired))
            yield SyntheticClient(ident,s.id,split,q,policy,r)


def evaluate_client(client):return evaluate_research(client.request,client.policy)


def population_manifest(config,clients):
    ids=[c.client_id for c in clients]
    if len(set(ids))!=len(ids) or len(ids)!=len(config.strata)*config.per_stratum:raise ValueError('incomplete/duplicate population')
    records=[{'client_id':c.client_id,'stratum':c.stratum_id,'split':c.split,'request_digest':c.request.request_digest,'policy':c.policy.model_dump(mode='json'),'ranks':c.ranks} for c in clients]
    m={'schema':'population-manifest-1','config':config.model_dump(mode='json',exclude_none=True),'config_digest':config.digest,'engine':json.loads(engine_fingerprint())['digest'],'design':('equal stratum counts; midpoint ranks; optional financial rank coupling; not survey weighted' if any(s.financial_rank_loadings is not None for s in config.strata) else 'equal stratum counts; independently permuted midpoint ranks; not survey weighted'),'calibration_verified':False,'records':records}
    m['population_digest']=_digest(m);return m
