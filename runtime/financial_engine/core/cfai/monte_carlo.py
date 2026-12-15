"""Fixed-strategy stochastic projection orchestration (research, age 95).
No probability estimation or optimizer changes. Preserve every requested path;
known coverage failures are not financial failures. Unexpected errors propagate.
"""
from dataclasses import dataclass, asdict
from decimal import Decimal as D, localcontext
import json
from pydantic import TypeAdapter
from .economics import EconomicPath
from .scenarios import ScenarioGenerator
from .projection import (ProjectionRequest, ProjectionRejected, Evaluation, evaluate,
                         DECIMAL_CONTEXT, _hash, _canonical, _unique, _constant)
from .research_readiness import ResearchPolicy, inspect_readiness, canonicalize_strategy
from .feasibility import FeasibilityPolicy, assess_feasibility

_PATH = TypeAdapter(EconomicPath)
VERSION = 'fixed_strategy_monte_carlo_v1'

@dataclass(frozen=True)
class PathEntry:
    path_id: int
    path: EconomicPath | None
    error: str | None = None
    def __post_init__(self):
        if type(self.path_id) is not int or not 0 <= self.path_id < 2**64:
            raise ValueError('invalid path ID')
        if self.path is None:
            if not isinstance(self.error,str) or not self.error: raise ValueError('missing generation error')
        elif not isinstance(self.path,EconomicPath) or self.error is not None:
            raise ValueError('invalid path entry')
    def record(self):
        return dict(path_id=self.path_id,path=asdict(self.path) if self.path else None,
                    path_digest=self.path.digest if self.path else None,error=self.error)

@dataclass(frozen=True)
class PathBank:
    generator_manifest_json: str
    end_year: int
    entries: tuple[PathEntry,...]
    def __post_init__(self):
        m=json.loads(self.generator_manifest_json,object_pairs_hook=_unique,parse_constant=_constant)
        if not isinstance(m,dict) or not isinstance(m.get('assumption_digest'),str): raise ValueError('invalid generator manifest')
        if type(self.end_year) is not int or not 2026<=self.end_year<=2199: raise ValueError('invalid bank horizon')
        if not isinstance(self.entries,tuple) or not self.entries: raise ValueError('nonempty immutable bank required')
        if any(not isinstance(e,PathEntry) for e in self.entries): raise ValueError('invalid entries')
        if len({e.path_id for e in self.entries})!=len(self.entries): raise ValueError('duplicate path ID')
        for e in self.entries:
            if e.path and (e.path.years[-1].year!=self.end_year or e.path.assumptions.digest!=m['assumption_digest']):
                raise ValueError('path does not match bank assumptions/horizon')
    @property
    def manifest(self): return json.loads(self.generator_manifest_json)
    @property
    def fingerprint(self):
        return _hash(dict(version=VERSION,generator=self.manifest,end_year=self.end_year,
                          entries=[(e.path_id,e.path.digest if e.path else None,e.error) for e in self.entries]))
    def to_json(self):
        return _canonical(dict(version=VERSION,generator=self.manifest,end_year=self.end_year,
                               entries=[e.record() for e in self.entries],fingerprint=self.fingerprint))
    @classmethod
    def from_json(cls,payload):
        obj=json.loads(payload,object_pairs_hook=_unique,parse_constant=_constant)
        if set(obj)!={'version','generator','end_year','entries','fingerprint'} or obj['version']!=VERSION: raise ValueError('bank schema/version mismatch')
        entries=[]
        for r in obj['entries']:
            if set(r)!={'path_id','path','path_digest','error'}: raise ValueError('entry schema mismatch')
            p=_PATH.validate_json(_canonical(r['path']),strict=True) if r['path'] is not None else None
            if r['path_digest']!=(p.digest if p else None): raise ValueError('path digest mismatch')
            entries.append(PathEntry(r['path_id'],p,r['error']))
        bank=cls(_canonical(obj['generator']),obj['end_year'],tuple(entries))
        if bank.fingerprint!=obj['fingerprint']: raise ValueError('bank fingerprint mismatch')
        return bank


def generate_bank(generator: ScenarioGenerator, path_ids, end_year: int):
    if not isinstance(generator,ScenarioGenerator): raise TypeError('ScenarioGenerator required')
    ids=tuple(path_ids)
    if not ids or any(type(i) is not int or not 0<=i<2**64 for i in ids) or len(set(ids))!=len(ids): raise ValueError('unique uint64 path IDs required')
    if type(end_year) is not int or not 2026<=end_year<=2199: raise ValueError('invalid end year')
    entries=[]
    for i in ids:
        try: entries.append(PathEntry(i,generator.path(i,end_year)))
        except (ValueError,ArithmeticError) as e:
            entries.append(PathEntry(i,None,f'{type(e).__name__}: {e}'))
    return PathBank(_canonical(generator.manifest),end_year,tuple(entries))

@dataclass(frozen=True)
class FixedStrategy:
    request: ProjectionRequest
    policy: ResearchPolicy
    submitted_digest: str
    @classmethod
    def prepare(cls,request,policy):
        # Baseline gate once, no path-specific strategy repair. Each actual
        # path subsequently gets the complete projection schema/preflight.
        q=ProjectionRequest.from_json(request.canonical_json())
        if q.synthetic_investments is None or not q.context.ordinary_amt:
            raise ValueError('explicit multi-pool and restricted AMT required')
        pol=ResearchPolicy.model_validate_json(policy.model_dump_json(),strict=True)
        report=inspect_readiness(q,pol)
        if not report.ready: raise ValueError(f'baseline research gate: {report.issues}')
        strategy=canonicalize_strategy(q,report.domain)
        return cls(q.model_copy(update={'strategy':strategy}),pol,q.request_digest)
    def check_bank(self,bank):
        if self.request.economic_path.assumptions.digest!=bank.manifest['assumption_digest']:
            raise ValueError('bank assumptions differ from fixed request')
        if bank.end_year<self.request.client_profile.birth_year+self.request.horizon_age:
            raise ValueError('bank does not cover lifetime')

@dataclass(frozen=True)
class PathOutcome:
    path_id: int
    path_digest: str | None
    status: str
    code: str | None
    message: str | None
    evaluation: Evaluation | None
    def record(self):
        r=self.evaluation.result if self.evaluation else None
        m=r.objectives if r else None
        # Never export unavailable objective scores as usable observations.
        ready=bool(r and r.objective_ready)
        with localcontext(DECIMAL_CONTEXT):
            return dict(path_id=self.path_id,path_digest=self.path_digest,status=self.status,code=self.code,message=self.message,
                        request_digest=r.request.request_digest if r else None,
                        evaluation_id=r.manifest['evaluation_id'] if r else None,
                        annual_digest=r.manifest['output_digest'] if r else None,
                        terminal_digest=r.manifest['terminal_digest'] if r else None,
                        objective_digest=r.manifest['objective_digest'] if r else None,
                        annual_years=len(r.rows) if r else 0,terminal_completed=bool(r and r.terminal),objective_ready=ready,
                        retirement_years=m.retirement_years if m else None,
                        retirement_fully_funded=m.retirement_fully_funded if ready else None,
                        first_retirement_shortfall_year=m.first_retirement_shortfall_year if ready else None,
                        retirement_funding_ratio=m.retirement_funding_ratio if ready else None,
                        real_terminal_wealth=m.terminal_after_tax_real if ready else None,
                        lifetime_tax_pv=m.lifetime_income_tax_pv if ready else None,
                        lifetime_unmet_expenses_pv=m.lifetime_unmet_expenses_pv if ready else None,
                        retirement_shortfall_pv=m.retirement_shortfall_pv if ready else None,
                        terminal_liabilities=m.terminal_liabilities if ready else None,
                        terminal_arrears=m.terminal_arrears if ready else None)

def evaluate_path(fixed:FixedStrategy,entry:PathEntry):
    if not isinstance(fixed,FixedStrategy) or not isinstance(entry,PathEntry): raise TypeError('typed strategy/path required')
    if entry.path is None: return PathOutcome(entry.path_id,None,'generation_failure','generation_failure',entry.error,None)
    if fixed.request.economic_path.assumptions.digest!=entry.path.assumptions.digest: raise ValueError('path assumptions mismatch')
    if entry.path.years[-1].year<fixed.request.client_profile.birth_year+fixed.request.horizon_age: raise ValueError('path horizon insufficient')
    q=fixed.request.model_copy(update={'economic_path':entry.path})
    with localcontext(DECIMAL_CONTEXT):
        e=evaluate(q)
        f=assess_feasibility(e,FeasibilityPolicy())
        code=e.code or (';'.join(f.reasons) if f.reasons else None)
        return PathOutcome(entry.path_id,entry.path.digest,f.status,code,e.message or (e.result.terminal_reason if e.result else None),e)

def evaluate_bank(fixed:FixedStrategy,bank:PathBank):
    fixed.check_bank(bank)
    return tuple(evaluate_path(fixed,e) for e in bank.entries)
