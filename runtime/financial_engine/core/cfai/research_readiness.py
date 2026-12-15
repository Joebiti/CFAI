"""Strict opt-in research boundary for later optimizer/population consumers.

The legacy projection API remains available for controlled comparisons. This
module never certifies legal eligibility or replaces the annual settlement engine.
"""
from dataclasses import dataclass, asdict
from decimal import Decimal as D, localcontext
from typing import Literal
from pydantic import BaseModel, ConfigDict, field_validator
from .models import Strategy, Money
from .projection import (ProjectionRequest, ProjectionRejected, Evaluation,
                         evaluate, engine_fingerprint, _hash, _preflight,
                         DECIMAL_CONTEXT)
from .parameters import ParameterProvider, baseline
from .registered import from_profile
from .lifecycle import validate
from .retirement import start_month_at_age
import json
from pydantic import ValidationError

Z=D(0)
OptionalBenefit=Literal['gis','gains','cwb','lift']

class ResearchPolicy(BaseModel):
    model_config=ConfigDict(extra='forbid',frozen=True,strict=True)
    # Explicit statement that no unmodeled noncapital losses exist at opening.
    no_noncapital_loss_history: Literal[True]
    # Must match the disabled policies exactly; never assume zero entitlement.
    excluded_benefits: tuple[OptionalBenefit,...]
    # Exclusion must be a deliberate study design rather than an intake omission.
    exclusion_reason: str
    # Explicit finite research search bound, not a recommended withdrawal.
    retirement_draw_max_real: Money
    @field_validator('no_noncapital_loss_history',mode='before')
    @classmethod
    def true_only(cls,v):
        if v is not True:raise ValueError('explicit true attestation required')
        return v

@dataclass(frozen=True)
class ReadinessIssue:
    code: str
    field: str
    message: str
    status: Literal['invalid_request','unsupported','unsupported_scenario']='invalid_request'

@dataclass(frozen=True)
class BenefitStatus:
    benefit: str
    status: Literal['assessed','ineligible','excluded','unsupported']
    method: str

@dataclass(frozen=True)
class GeneDomain:
    # Joint tuples, not independent ranges: preserving retirement/CPP/OAS dependencies.
    age_tuples: tuple[tuple[int,int,int],...]
    equity_min: D
    equity_max: D
    rrsp_active: bool
    fhsa_active: bool
    debt_active: bool
    retirement_draw_max_real: D
    fhsa_transfer_max: D
    # All other shares [0,1], RRSP/TFSA/FHSA jointly <= 1.
    withdrawal_policies: tuple[str,...]=('taxable_first','registered_first','tfsa_first')

@dataclass(frozen=True)
class ReadinessReport:
    issues: tuple[ReadinessIssue,...]
    benefits: tuple[BenefitStatus,...]
    domain: GeneDomain | None
    @property
    def ready(self): return not self.issues and self.domain is not None and bool(self.domain.age_tuples)


def _benefit_status(q,policy):
    p,c=q.client_profile,q.context
    cpp='observed' if p.cpp.receiving else 'earnings_history' if c.cpp_earnings_policy else 'fixed_age65_anchor'
    cpp_ok=(p.cpp.monthly_amount is not None and p.cpp.start_year is not None) if p.cpp.receiving else (c.cpp_earnings_policy is not None or p.cpp_monthly_at_65 is not None)
    oas_ok=p.oas_residency_years is not None and c.continued_canadian_residence and (not p.oas.receiving or (p.oas.monthly_amount is not None and p.oas.start_year is not None))
    out=[BenefitStatus('cpp','assessed' if cpp_ok else 'unsupported',cpp),BenefitStatus('oas','assessed' if oas_ok else 'unsupported','observed' if p.oas.receiving else 'continuous_residence_scenario')]
    disabled={'gis':c.gis_mode=='exclude','gains':c.gains_policy is None,'cwb':c.cwb_policy is None,'lift':c.lift_ordinary_eligible is None}
    for name,off in disabled.items():
        if name=='gis' and (p.gis.receiving or c.gis_special_assessments):
            out.append(BenefitStatus(name,'unsupported','observed_or_special_gis_not_rankable'))
        elif off:
            out.append(BenefitStatus(name,'excluded' if name in policy.excluded_benefits else 'unsupported','explicit_study_exclusion' if name in policy.excluded_benefits else 'no_policy'))
        elif name=='lift' and c.lift_ordinary_eligible is False:
            out.append(BenefitStatus(name,'ineligible','caller_attested_not_eligible_for_ordinary_lift'))
        else: out.append(BenefitStatus(name,'assessed','ordinary_model_policy'))
    return tuple(out),{k for k,v in disabled.items() if v}


def _pension_ages(p,name,lo,hi):
    b=getattr(p,name)
    return tuple(a for a in range(lo,hi+1) if (start_month_at_age(p.birth_year,p.birth_month,a)==(b.start_year,b.start_month) if b.receiving else start_month_at_age(p.birth_year,p.birth_month,a)>=(2026,1)))


def _domain(q,policy):
    p,c=q.client_profile,q.context; a=p.accounts; age=2026-p.birth_year
    # Only remove a gene when it is provably inert throughout the horizon.
    fhsa=(age<=71 and (a.fhsa_open_year is not None and not a.fhsa_closed and not a.fhsa_contributions_blocked and (a.fhsa_lifetime_contributions+a.fhsa_lifetime_rrsp_transfers)<40000 or a.fhsa_open_year is None and p.fhsa_eligible is True and not p.residence and c.continued_canadian_residence))
    debt=any(d.balance>0 for d in p.debts) or bool(p.residence and p.residence.mortgage and p.residence.mortgage.annual_extra_limit>0)
    base=Strategy(retirement_age=p.retirement_age_min,cpp_age=65,oas_age=65,rrsp_share=Z,tfsa_share=Z,fhsa_share=Z,equity_working=p.equity_min,equity_retired=p.equity_min,withdrawal_policy='taxable_first')
    ages=[]
    for r in range(p.retirement_age_min,p.retirement_age_max+1):
        for cpp in _pension_ages(p,'cpp',60,70):
            for oas in _pension_ages(p,'oas',65,70):
                # Current adapter cannot support late qualification; partial GIS/GAINS also excluded.
                if not p.oas.receiving:
                    at65=min(47,p.oas_residency_years+65-age)
                    atstart=min(oas-18,p.oas_residency_years+oas-age)
                    if at65<10 or (c.gis_mode=='regular_prior_income' and atstart<40): continue
                s=base.model_copy(update={'retirement_age':r,'cpp_age':cpp,'oas_age':oas})
                try: validate(p,s,c)
                except (ValueError,NotImplementedError): continue
                ages.append((r,cpp,oas))
    return GeneDomain(tuple(ages),p.equity_min,p.equity_max,age<=71,bool(fhsa),debt,policy.retirement_draw_max_real,D(16000) if fhsa else Z)


def inspect_readiness(request: ProjectionRequest,policy: ResearchPolicy):
    with localcontext(DECIMAL_CONTEXT):
        return _inspect_readiness(request,policy)

def _inspect_readiness(request,policy):
    if not isinstance(policy,ResearchPolicy) or not isinstance(request,ProjectionRequest): raise TypeError('typed request and policy required')
    policy=ResearchPolicy.model_validate_json(policy.model_dump_json(),strict=True)
    q=ProjectionRequest.from_json(request.canonical_json()); p,c=q.client_profile,q.context;a=p.accounts
    issues=[]
    def add(code,field,message,status='invalid_request'): issues.append(ReadinessIssue(code,field,message,status))
    def require(path,value):
        if value is None: add('missing',path,'explicit value required; zero and unknown differ')
    if q.purpose!='research' or q.horizon_age!=95: add('research_horizon','purpose/horizon_age','research gate requires research purpose and age-95 horizon')
    benefits,disabled=_benefit_status(q,policy)
    if len(set(policy.excluded_benefits))!=len(policy.excluded_benefits) or set(policy.excluded_benefits)!=disabled or (disabled and not policy.exclusion_reason.strip()):
        add('benefit_exclusions','policy.excluded_benefits','declare exactly the disabled benefit policies with a nonblank study reason')
    for b in benefits:
        if b.status=='unsupported': add('benefit_unsupported',b.benefit,b.method,'unsupported')
    for f in ('rrsp_room','tfsa_room','unused_rrsp_deductions','rrsp_excess_contributions','tfsa_withdrawals_previous_year'): require('accounts.'+f,getattr(a,f))
    for f in ('capital_loss_carryforward','tuition_carryforward_federal','employer_pension_annual','oas_residency_years','fhsa_eligible'): require(f,getattr(p,f))
    if a.rrif: require('accounts.rrif_open_year',a.rrif_open_year)
    if a.rrsp_excess_contributions: add('rrsp_excess','accounts.rrsp_excess_contributions','excess history not supported','unsupported')
    if p.tuition_carryforward_federal: add('tuition','tuition_carryforward_federal','nonzero history not supported','unsupported')
    if p.employer_pension_annual:
        require('pension_start_age',p.pension_start_age);require('pension_indexation',p.pension_indexation)
        if p.status!='retired':require('context.annual_pension_adjustment_at_base',c.annual_pension_adjustment_at_base)
    if p.marital_status not in ('single','divorced','widowed') or p.dependants: add('household','marital_status/dependants','household/dependant engine not supported','unsupported')
    if p.cpp.receiving and c.cpp_earnings_policy: add('cpp_policy','context.cpp_earnings_policy','observed CPP cannot be replaced by earnings estimate')
    if c.gis_mode=='regular_prior_income' and p.oas.receiving:
        band='oas_75' if start_month_at_age(p.birth_year,p.birth_month,75)<=(2026,1) else 'oas_65'
        if not c.observed_full_oas_confirmed or p.oas_residency_years is not None and p.oas_residency_years<40 or p.oas.monthly_amount is not None and p.oas.monthly_amount<D(baseline('retirement')[band][0]):
            add('partial_oas_gis','oas','ordinary GIS needs verified full OAS','unsupported')
    if c.gis_mode=='regular_prior_income' and c.gis_future_policy=='reject':add('future_gis','context.gis_future_policy','explicit future GIS scenario required','unsupported')
    if c.gains_policy and c.gains_policy.future_policy=='reject':add('future_gains','context.gains_policy','explicit future GAINS scenario required','unsupported')
    if c.cwb_policy and any(y>p.birth_year+q.horizon_age for y,_ in c.cwb_policy.advances_by_year):add('advance_horizon','context.cwb_policy','advance payment outside horizon')
    if any(getattr(a,k) is not None for k in ('taxable_interest_share','taxable_eligible_dividend_share','taxable_foreign_income_share')):add('taxable_composition','accounts','custom taxable composition unsupported','unsupported')
    if a.rrif_elected_spouse_birth_year is not None:add('spouse_rrif','accounts.rrif_elected_spouse_birth_year','spouse election unsupported','unsupported')
    try: from_profile(p,supported_history_confirmed=c.supported_history_confirmed,birthday_jan1=c.birthday_jan1)
    except (ValueError,NotImplementedError) as e: add('registered_history','accounts',str(e))
    if issues:return ReadinessReport(tuple(issues),benefits,None)
    with localcontext(DECIMAL_CONTEXT):
        domain=_domain(q,policy)
    if not domain.age_tuples: add('empty_age_domain','strategy','no supported joint retirement/CPP/OAS ages','unsupported')
    # Preflight a representative candidate with neutral allocations. This is not
    # a promise that every path is supported; actual evaluation repeats preflight.
    if domain.age_tuples:
        r,cpp,oas=domain.age_tuples[0]
        s=Strategy(retirement_age=r,cpp_age=cpp,oas_age=oas,rrsp_share=Z,tfsa_share=Z,fhsa_share=Z,equity_working=p.equity_min,equity_retired=p.equity_min,withdrawal_policy='taxable_first')
        # GIS history can be age-dependent; don't reject all ages based on a single early start.
        # Check all tuples when there is a candidate-dependent historical-income requirement.
        usable=[]; last_error=None; checked={}; provider=ParameterProvider(q.financial_parameters)
        for ages in domain.age_tuples:
            r,cpp,oas=ages
            key=(r,oas) # same working years and OAS start; CPP validation already per tuple
            if key not in checked:
                candidate=s.model_copy(update={'retirement_age':r,'cpp_age':cpp,'oas_age':oas})
                try: _preflight(q.model_copy(update={'strategy':candidate}),provider);checked[key]=True
                except ProjectionRejected as e: checked[key]=False;last_error=e
            if checked[key]: usable.append(ages)
        if not usable:
            add(last_error.code,'projection',str(last_error),last_error.status)
        domain=GeneDomain(tuple(usable),domain.equity_min,domain.equity_max,domain.rrsp_active,domain.fhsa_active,domain.debt_active,domain.retirement_draw_max_real,domain.fhsa_transfer_max)
    return ReadinessReport(tuple(issues),benefits,domain)


def canonicalize_strategy(request: ProjectionRequest,domain: GeneDomain):
    """Reject illegal age tuples; normalize only provably inactive genes.
    Allocations with zero opening room can matter later; do not erase them.
    """
    q=ProjectionRequest.from_json(request.canonical_json());p=q.client_profile;s=q.strategy
    if (s.retirement_age,s.cpp_age,s.oas_age) not in domain.age_tuples:raise ProjectionRejected('gene_age_tuple','age tuple outside supported domain')
    if any(not domain.equity_min<=x<=domain.equity_max for x in (s.equity_working,s.equity_retired)):raise ProjectionRejected('gene_equity','equity outside profile bounds')
    # FHSA unavailable is a policy violation, not permission to silently alter a request.
    if not domain.fhsa_active and (s.fhsa_share or s.fhsa_rrsp_transfer_target):raise ProjectionRejected('gene_fhsa','FHSA participation unavailable')
    u={}
    if not domain.rrsp_active:u['rrsp_share']=Z
    if not domain.debt_active:u['debt_surplus_share']=Z
    if p.status=='retired' or s.retirement_age<=2026-p.birth_year:u['equity_working']=domain.equity_min
    if not s.retirement_draw_real or s.retirement_draw_end_age is not None and s.retirement_draw_end_age<=max(2026-p.birth_year,s.retirement_age):
        u.update(retirement_draw_real=Z,retirement_draw_end_age=None)
    elif s.retirement_draw_end_age==96:u['retirement_draw_end_age']=None
    if u.get('retirement_draw_real',s.retirement_draw_real)>domain.retirement_draw_max_real:raise ProjectionRejected('gene_draw_bound','gross retirement draw exceeds explicit research bound')
    if s.fhsa_rrsp_transfer_target>domain.fhsa_transfer_max:raise ProjectionRejected('gene_transfer_bound','direct transfer exceeds modeled maximum annual room')
    # Canonical decimal representation for cache keys (1, 1.0, 1.00).
    with localcontext(DECIMAL_CONTEXT):
        data=s.model_copy(update=u).model_dump()
        for k,v in data.items():
            if isinstance(v,D):
                f=format(v,'f'); data[k]=D(f.rstrip('0').rstrip('.') if '.' in f else f) if v else Z
        return Strategy.model_validate(data)


@dataclass(frozen=True)
class ResearchEvaluation:
    readiness: ReadinessReport
    evaluation: Evaluation
    manifest: dict | None


def evaluate_research(request: ProjectionRequest,policy: ResearchPolicy):
    """Authoritative strict entry for future population/optimizer consumers.
    Preserve coverage failures and financially unfunded completed results.
    """
    try: report=inspect_readiness(request,policy)
    except ProjectionRejected as e:return ResearchEvaluation(ReadinessReport((ReadinessIssue(e.code,'request',str(e),e.status),),(),None),Evaluation(e.status,code=e.code,message=str(e)),None)
    except ValidationError as e:return ResearchEvaluation(ReadinessReport((ReadinessIssue('research_policy','policy',str(e)),),(),None),Evaluation('invalid_request',code='research_policy',message=str(e)),None)
    return _evaluate_with_report(request,policy,report)


def _fixed_inputs(request):
    return {k:v for k,v in json.loads(request.canonical_json()).items() if k!='strategy'}


@dataclass(frozen=True)
class PreparedResearch:
    """Reuse the readiness report only for identical fixed inputs. Every
    candidate still passes schema, strategy validation and projection preflight.
    """
    request: ProjectionRequest
    policy: ResearchPolicy
    report: ReadinessReport
    fixed_digest: str

    def evaluate(self, request):
        if not isinstance(request,ProjectionRequest) or _hash(_fixed_inputs(request))!=self.fixed_digest:
            raise ValueError('prepared research fixed inputs changed')
        return _evaluate_with_report(request,self.policy,self.report)


def prepare_research(request,policy):
    q=ProjectionRequest.from_json(request.canonical_json())
    p=ResearchPolicy.model_validate_json(policy.model_dump_json(),strict=True)
    report=inspect_readiness(q,p)
    return PreparedResearch(q,p,report,_hash(_fixed_inputs(q)))


def _evaluate_with_report(request,policy,report):
    if not report.ready:
        issue=report.issues[0];return ResearchEvaluation(report,Evaluation(issue.status,code=issue.code,message=issue.message),None)
    try: strategy=canonicalize_strategy(request,report.domain)
    except ProjectionRejected as e:return ResearchEvaluation(report,Evaluation(e.status,code=e.code,message=str(e)),None)
    canonical=request.model_copy(update={'strategy':strategy})
    outcome=evaluate(canonical)
    pol=policy.model_dump(mode='json');pol['excluded_benefits']=sorted(pol['excluded_benefits'])
    manifest={'schema':'research-readiness-1','policy':pol,'domain':asdict(report.domain),'benefits':[asdict(b) for b in report.benefits],'engine':json.loads(engine_fingerprint())['digest'],'canonical_request_digest':canonical.request_digest,'submitted_request_digest':request.request_digest,'evaluation_status':outcome.status,'evaluation_code':outcome.code,'projection_evaluation_id':outcome.result.manifest['evaluation_id'] if outcome.result else None}
    manifest['research_comparison_id']=_hash({'fixed_inputs':{k:v for k,v in json.loads(canonical.canonical_json()).items() if k!='strategy'},'policy':pol,'domain':manifest['domain'],'engine':manifest['engine']})
    manifest['research_digest']=_hash(manifest)
    return ResearchEvaluation(report,outcome,manifest)
