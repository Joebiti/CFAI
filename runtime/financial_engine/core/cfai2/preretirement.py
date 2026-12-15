"""Phase 1: fixed retirement boundary, three objective contracts, native NSGA-II adapter.

The inherited calendar-year convention treats the retirement year as entirely
retired. We value at the preceding December 31 (opening of retirement year),
not at an invented birthday or at death. No post-boundary cash flows.
"""
from dataclasses import dataclass, asdict, replace
from decimal import Decimal as D, localcontext, ROUND_DOWN
from hashlib import sha256
from pathlib import Path
from random import Random
from typing import Literal
import json
from pydantic import BaseModel, ConfigDict, Field, model_validator
from cfai.models import Strategy
from cfai.projection import (ProjectionRequest, evaluate as legacy_evaluate, DECIMAL_CONTEXT,
                             _canonical, _hash, _unique, _constant, engine_fingerprint)
from cfai.research_readiness import ResearchPolicy
from cfai.risk_metrics import tail_mean, distribution
from cfai.monte_carlo import PathBank
from cfai.optimizer import (Candidate, Score, ranking, environmental, archive, offspring,
                            random_genes)

VERSION = 'cfai2_phase1_v1'
Z = D(0)
ONE = D(1)
GENES = ('rrsp_share','tfsa_share','fhsa_share','equity_working',
         'taxable_surplus_share','debt_surplus_share','fhsa_rrsp_transfer_target')

class FeasibilityPolicy(BaseModel):
    model_config = ConfigDict(extra='forbid', frozen=True, strict=True)
    # Mandatory payments/expenses/arrears cannot be switched off in this mode.
    require_cash_reserve: bool = True
    minimum_path_success: D = Field(default=D('0.95'),ge=0,le=1,allow_inf_nan=False)

class RetirementRequest(BaseModel):
    model_config = ConfigDict(extra='forbid', frozen=True, strict=True)
    schema_version: Literal['cfai2.1']='cfai2.1'
    source: ProjectionRequest
    research_policy: ResearchPolicy
    retirement_age: int = Field(default=65, ge=19, le=95)
    wealth_target_real: D = Field(ge=0,allow_inf_nan=False)
    feasibility: FeasibilityPolicy = Field(default_factory=FeasibilityPolicy)

    @model_validator(mode='after')
    def validate_boundary(self):
        p,c=self.source.client_profile,self.source.context
        if p.status=='retired' or self.retirement_age<=2026-p.birth_year:
            raise ValueError('already retired or no future working year; use original CFAI for retired clients')
        if self.source.economic_path.years[-1].year < self.last_year:
            raise ValueError('economic path does not cover last working year')
        if not c.ordinary_amt:
            raise ValueError('restricted ordinary AMT assessment required')
        if self.source.synthetic_investments is None:
            raise ValueError('explicit synthetic multi-pool assumption required in Phase 1')
        disabled={k for k,v in {'gis':c.gis_mode=='exclude','gains':c.gains_policy is None,
                  'cwb':c.cwb_policy is None,'lift':c.lift_ordinary_eligible is None}.items() if v}
        if set(self.research_policy.excluded_benefits)!=disabled or len(self.research_policy.excluded_benefits)!=len(disabled) or (disabled and not self.research_policy.exclusion_reason.strip()):
            raise ValueError('explicit matching benefit exclusions required')
        a=p.accounts
        if any(getattr(a,k) is None for k in ('rrsp_room','tfsa_room','unused_rrsp_deductions','rrsp_excess_contributions','tfsa_withdrawals_previous_year')) or any(getattr(p,k) is None for k in ('capital_loss_carryforward','tuition_carryforward_federal','employer_pension_annual','oas_residency_years','fhsa_eligible')):
            raise ValueError('explicit financial history required')
        if a.rrsp_excess_contributions or p.tuition_carryforward_federal:
            raise ValueError('unsupported opening excess RRSP or tuition carryforward')
        if c.gis_special_assessments or p.gis.receiving:
            raise ValueError('unreconciled or observed GIS not supported by this research boundary')
        if c.cwb_policy and any(y>self.last_year for y,_ in c.cwb_policy.advances_by_year):
            raise ValueError('CWB advance schedule extends outside new horizon; revise explicitly')
        return self

    @property
    def last_year(self): return self.source.client_profile.birth_year+self.retirement_age-1
    @property
    def years(self): return self.last_year-2026+1
    @classmethod
    def from_json(cls,payload):
        json.loads(payload,object_pairs_hook=_unique,parse_constant=_constant)
        return cls.model_validate_json(payload,strict=True)
    def canonical_json(self): return _canonical(self.model_dump(mode='json'))

    def adapt(self, strategy=None, path=None):
        """Replace legacy search range with user's explicit fixed retirement date.
        CPP/OAS and emergency withdrawal order remain fixed supplied assumptions.
        Legacy retirement-only loci cannot affect the new evaluation.
        """
        old=self.source.strategy; s=strategy or old
        if strategy is not None and (s.retirement_age!=self.retirement_age or s.cpp_age!=old.cpp_age or s.oas_age!=old.oas_age or s.withdrawal_policy!=old.withdrawal_policy):
            raise ValueError('fixed retirement, benefit or withdrawal assumptions changed')
        s=s.model_copy(update={'retirement_age':self.retirement_age,'equity_retired':s.equity_working,
                                'retirement_draw_real':Z,'retirement_draw_end_age':None})
        p=self.source.client_profile.model_copy(update={'retirement_age_min':self.retirement_age,'retirement_age_max':self.retirement_age})
        economic=path or self.source.economic_path
        if economic.assumptions.digest!=self.source.economic_path.assumptions.digest or economic.years[-1].year<self.last_year:
            raise ValueError('economic path assumptions or coverage differ from fixed request')
        economic=replace(economic,years=tuple(y for y in economic.years if y.year<=self.last_year))
        q=self.source.model_copy(update={'client_profile':p,'strategy':s,'economic_path':economic,
                                         'horizon_age':self.retirement_age-1,'purpose':'research'})
        return ProjectionRequest.from_json(q.canonical_json())

@dataclass(frozen=True)
class PathAssessment:
    status: str
    reasons: tuple[str,...]
    metrics: dict | None
    score: Score
    legacy_report: dict | None = None


def _unavailable(status, reasons, report=None):
    return PathAssessment(status,tuple(reasons),None,Score(None,None,status,tuple(reasons)),report)


def evaluate(request: RetirementRequest, strategy=None, path=None, *, full_report=False):
    if not isinstance(request,RetirementRequest): raise TypeError('RetirementRequest required')
    with localcontext(DECIMAL_CONTEXT):
        q=request.adapt(strategy,path)
        e=legacy_evaluate(q)
        if e.status!='completed': return _unavailable('coverage_failure',(e.status,e.code or 'unknown',e.message or ''))
        r=e.result; rows=r.rows; s=r.closing_state
        if len(rows)!=request.years or rows[-1].year!=request.last_year or not all(x.working for x in rows):
            raise ArithmeticError('pre-retirement chronology violated')
        report=json.loads(r.to_json()) if full_report else None
        if r.terminal is None: return _unavailable('objective_not_ready',('terminal_unsupported',r.terminal_reason or ''),report)
        if r.objectives.amt_flags: return _unavailable('objective_not_ready',('potential_amt_unmodeled',),report)
        t=r.terminal; wealth=q.economic_path.real_closing(t.after_tax_net_worth,request.last_year)
        loss=max(Z,request.wealth_target_real-wealth)
        violations=(('unmet_expenses',sum((x.annual.unmet_expenses for x in rows),Z)),
                    ('debt_payments',sum((x.annual.debt_payment_shortfall for x in rows),Z)),
                    ('arrears',max(x.annual.closing.tax_arrears+x.annual.closing.payroll_arrears+x.annual.closing.business_arrears for x in rows)))
        if request.feasibility.require_cash_reserve:
            violations+= (('cash_reserve',max(x.annual.reserve_shortfall for x in rows)),)
        reasons=tuple(k for k,v in violations if v>0)
        status='financially_infeasible' if reasons else 'feasible'
        # All violations are CAD amounts, not a probability. Deterministic
        # third objective is one-path loss only; never label it stochastic CVaR.
        score=Score((-wealth,r.objectives.income_tax_pv,loss),sum((v for _,v in violations),Z),status,reasons,violations=violations)
        metrics=dict(years=len(rows),first_year=rows[0].year,last_working_year=rows[-1].year,
                     retirement_year=rows[-1].year+1,retirement_age=request.retirement_age,
                     market_net_worth_nominal=s.comprehensive_net_worth,
                     market_net_worth_real=q.economic_path.real_closing(s.comprehensive_net_worth,request.last_year),
                     after_tax_wealth_nominal=t.after_tax_net_worth,after_tax_wealth_real=wealth,
                     gross_liquid_financial_assets_nominal=s.cash+s.registered.tfsa+s.taxable.value,
                     cash_nominal=s.cash,tfsa_nominal=s.registered.tfsa,taxable_nominal=s.taxable.value,
                     liabilities_nominal=s.liabilities,retained_home_value=t.retained_home_value,
                     hypothetical_incremental_income_tax=t.incremental_income_tax,
                     hypothetical_incremental_cwb=t.incremental_cwb_cash,
                     incurred_income_tax_nominal=r.objectives.income_tax_nominal,
                     incurred_income_tax_pv=r.objectives.income_tax_pv,
                     wealth_target_real=request.wealth_target_real,terminal_shortfall_real=loss,
                     valuation_method='same_final_working_year_hypothetical_financial_liquidation_home_retained',
                     valuation_is_not_actual_sale=True,final_taxable_surplus_retained_in_cash=True,
                     legacy_evaluation_id=r.manifest['evaluation_id'],legacy_engine_digest=r.manifest['engine']['digest'],
                     objective_contract='negative_real_after_tax_wealth__incurred_income_tax_pv__one_path_shortfall',
                     legacy_warnings=r.manifest['warnings'])
        return PathAssessment(status,reasons,metrics,score,report)


def fingerprint():
    return sha256(Path(__file__).read_bytes()).hexdigest()


def make_report(request):
    request=RetirementRequest.from_json(request.canonical_json())
    record=asdict(evaluate(request,full_report=True))
    manifest=dict(version=VERSION,source_digest=fingerprint(),request=json.loads(request.canonical_json()),
                  request_digest=_hash(json.loads(request.canonical_json())),result_digest=_hash(record))
    return _canonical(dict(manifest=manifest,result=record))


def replay_report(payload):
    obj=json.loads(payload,object_pairs_hook=_unique,parse_constant=_constant)
    m=obj['manifest']
    if m['version']!=VERSION or m['source_digest']!=fingerprint() or m['request_digest']!=_hash(m['request']) or m['result_digest']!=_hash(obj['result']):
        raise ValueError('report identity/digest mismatch')
    current=json.loads(make_report(RetirementRequest.from_json(_canonical(m['request']))))
    # Environment metadata is provenance, not a financial output. Permit only
    # runtime-version differences in the legacy manifest on cross-platform replay.
    def comparable(x):
        x=json.loads(_canonical(x));x['manifest'].pop('result_digest')
        report=x['result']['legacy_report']
        if report: report['manifest'].pop('runtime',None)
        return x
    if comparable(obj)!=comparable(current): raise ValueError('replayed financial outputs differ')
    return current

@dataclass(frozen=True)
class BankAssessment:
    score: Score
    observations: tuple[dict,...]
    metrics: dict


def assess_bank(request,bank,strategy=None):
    if not isinstance(bank,PathBank): raise TypeError('PathBank required')
    if bank.end_year!=request.last_year or bank.manifest['assumption_digest']!=request.source.economic_path.assumptions.digest:
        raise ValueError('bank horizon or assumptions differ')
    # Preserve every path. Constructed stress banks are not IID probabilities.
    iid=(bank.manifest.get('kind')!='constructed_not_iid' and type(bank.manifest.get('seed')) is int and all(k in bank.manifest for k in ('risk_digest','mean_policy','rng','version')))
    if not iid: raise ValueError('generated IID bank required for sample probability/CVaR')
    with localcontext(DECIMAL_CONTEXT):
        obs=[]; values=[]; feasible=0
        for entry in bank.entries:
            if entry.path is None:
                obs.append(dict(path_id=entry.path_id,status='generation_failure',reason=entry.error));continue
            a=evaluate(request,strategy,entry.path)
            obs.append(dict(path_id=entry.path_id,path_digest=entry.path.digest,status=a.status,reasons=a.reasons,metrics=a.metrics))
            if a.score.objectives is not None:
                values.append(a.score.objectives);feasible+=a.status=='feasible'
        n=len(obs); unavailable=n-len(values)
        m=dict(n=n,unavailable=unavailable,feasible_paths=feasible,financial_failure_paths=len(values)-feasible,
               bank_digest=bank.fingerprint,generator_manifest=bank.manifest,source_digest=fingerprint(),
               request_digest=_hash(json.loads(request.canonical_json())),tail_mass=D('.05'),risk_status=bank.manifest.get('risk_status'),
               objective_contract='negative_mean_real_after_tax_wealth__mean_incurred_tax_pv__upper_tail_shortfall_CVaR95')
        if unavailable:
            m['sample_success_bounds']=(D(feasible)/n,D(feasible+unavailable)/n)
            return BankAssessment(Score(None,None,'objective_not_ready',('incomplete_bank',)),tuple(obs),m)
        success=D(feasible)/n; v=max(Z,request.feasibility.minimum_path_success-success)
        wealth=tuple(-x[0] for x in values); tax=tuple(x[1] for x in values); loss=tuple(x[2] for x in values)
        cvar=tail_mean(loss,upper=True)
        m.update(sample_success=success,wealth=distribution(wealth),tax_pv=distribution(tax),
                 shortfall_cvar95=cvar,lower_tail_wealth95=tail_mean(wealth),
                 probability_missing_target=D(sum(x>0 for x in loss))/n)
        score=Score((-sum(wealth,Z)/n,sum(tax,Z)/n,cvar),v,'financially_infeasible' if v else 'feasible',('sample_financial_success',) if v else (),violations=(('sample_financial_success',v),))
        return BankAssessment(score,tuple(obs),m)

@dataclass(frozen=True)
class SearchSettings:
    population_size:int=8
    generations:int=2
    seed:int=3373
    grid:int=20
    mutation_probability:float=1/len(GENES)
    crossover_probability:float=.9
    def __post_init__(self):
        if type(self.population_size) is not int or not 4<=self.population_size<=1000 or type(self.generations) is not int or not 0<=self.generations<=1000 or type(self.grid) is not int or not 2<=self.grid<=1000 or type(self.seed) is not int or not 0<=self.seed<2**63 or not 0<=self.mutation_probability<=1 or not 0<=self.crossover_probability<=1:
            raise ValueError('invalid Phase 1 search settings')


def decode(genes,request,grid):
    if type(grid) is not int or grid<2 or len(genes)!=len(GENES) or any(type(g) is not int or not 0<=g<=grid for g in genes): raise ValueError('invalid pre-retirement chromosome')
    p=request.source.client_profile; a=p.accounts; s=request.adapt().strategy
    age=2026-p.birth_year
    v=[D(g)/grid for g in genes]
    fhsa=(age<=71 and ((a.fhsa_open_year is not None and not a.fhsa_closed and not a.fhsa_contributions_blocked and a.fhsa_lifetime_contributions is not None and a.fhsa_lifetime_rrsp_transfers is not None and a.fhsa_lifetime_contributions+a.fhsa_lifetime_rrsp_transfers<40000) or (a.fhsa_open_year is None and p.fhsa_eligible is True and not p.residence and request.source.context.continued_canadian_residence)))
    rr,tf,fh=v[:3]; rr=rr if age<=71 else Z; fh=fh if fhsa else Z
    total=rr+tf+fh
    if total>ONE: rr,tf,fh=((x/total).quantize(D('.000001'),rounding=ROUND_DOWN) for x in (rr,tf,fh))
    eq=p.equity_min+(p.equity_max-p.equity_min)*v[3]
    debt=any(x.balance>0 for x in p.debts) or bool(p.residence and p.residence.mortgage and p.residence.mortgage.annual_extra_limit>0)
    data=s.model_dump();data.update(rrsp_share=rr,tfsa_share=tf,fhsa_share=fh,equity_working=eq,equity_retired=eq,
        taxable_surplus_share=v[4],debt_surplus_share=v[5] if debt else Z,
        fhsa_rrsp_transfer_target=(v[6]*16000).quantize(D('.01')) if fhsa else Z)
    for k,x in data.items():
        if isinstance(x,D): data[k]=x.normalize() if x else Z
    return Strategy.model_validate(data)


def search(request,settings=SearchSettings(),bank=None):
    """Small Phase 1 native search harness; no retirement/benefit age loci.
    Full production optimizer and independently validated risk arrive in phases 8/9.
    """
    with localcontext(DECIMAL_CONTEXT):
        rng=Random(settings.seed); limits=(settings.grid,)*len(GENES);cache={};attempts=[];history=[]
        def proposal(g):
            s=decode(g,request,settings.grid);key=s.model_dump_json()
            if key not in cache: cache[key]=(assess_bank(request,bank,s) if bank else evaluate(request,s)).score
            c=Candidate(g,key,s,cache[key]);attempts.append(c);return c
        pop=[proposal(random_genes(rng,limits)) for _ in range(settings.population_size)]
        def record():
            f,l=archive(attempts);history.append(dict(attempts=len(attempts),unique=len(cache),pareto=len(f),least_violation=len(l),unavailable=sum(s.objectives is None for s in cache.values())))
        record()
        for _ in range(settings.generations):
            ranks=ranking(pop)
            def tournament():
                i,j=rng.sample(range(len(pop)),2);return pop[i if ranks[i]<ranks[j] else j if ranks[j]<ranks[i] else rng.choice((i,j))].genes
            kids=[proposal(offspring(rng,tournament(),tournament(),limits,settings)) for _ in range(settings.population_size)]
            pop=environmental(pop+kids,settings.population_size);record()
        f,l=archive(attempts)
        fixed=json.loads(request.canonical_json());fixed['source'].pop('strategy');fixed['fixed_assumptions']={k:getattr(request.source.strategy,k) for k in ('cpp_age','oas_age','withdrawal_policy')}
        def record_candidate(c):
            return dict(genes=c.genes,key=c.key,strategy=c.strategy.model_dump(mode='json'),score=asdict(c.score))
        engine=json.loads(engine_fingerprint())['digest']
        return dict(version=VERSION,source_digest=fingerprint(),legacy_engine_digest=engine,comparison_id=_hash(dict(fixed=fixed,source=fingerprint(),engine=engine,bank=bank.fingerprint if bank else None)),
                    mode='stochastic_sample' if bank else 'deterministic_diagnostic',genes=GENES,settings=asdict(settings),history=history,
                    pareto=tuple(record_candidate(c) for c in f),least_violation=tuple(record_candidate(c) for c in l),attempts=tuple(record_candidate(c) for c in attempts))
