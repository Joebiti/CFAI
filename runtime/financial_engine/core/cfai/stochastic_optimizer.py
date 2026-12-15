"""Phase 8D.1: fixed-bank sample-average NSGA-II, research only.
Reuse native mixed-domain operators. No imputation or adaptive bank changes.
The chance constraint is empirical, not a confidence guarantee.
"""
from dataclasses import dataclass
from decimal import Decimal as D, localcontext
from random import Random
import json
from .projection import DECIMAL_CONTEXT, _hash, engine_fingerprint
from .monte_carlo import FixedStrategy, PathBank, evaluate_path
from .risk_metrics import RiskObservation, aligned, summarize
from .optimizer import SearchConfig, Score, Candidate, bounds, decode, random_genes, offspring, ranking, environmental, archive

Z=D(0)
@dataclass(frozen=True)
class StochasticPolicy:
    minimum_lifetime_success: D = D('.90')
    def __post_init__(self):
        if not isinstance(self.minimum_lifetime_success,D) or not self.minimum_lifetime_success.is_finite() or not Z<=self.minimum_lifetime_success<=1:
            raise ValueError('success threshold must be Decimal in [0,1]')

@dataclass(frozen=True)
class BankAssessment:
    score: Score
    metrics: dict
    observations: tuple[RiskObservation,...]


def assess_bank(bank, observations, policy):
    _iid_bank(bank)
    if not isinstance(policy,StochasticPolicy): raise TypeError('typed stochastic policy required')
    with localcontext(DECIMAL_CONTEXT):
        obs=aligned(bank,observations); m=summarize(bank,obs,iid=True)
        if m['unavailable']:
            score=Score(None,None,'objective_not_ready',('incomplete_bank',))
        else:
            n=D(len(obs)); success=D(m['strict_success']['successes'])/n
            v=max(Z,policy.minimum_lifetime_success-success)
            values=tuple(sum((o.values[i] for o in obs),Z)/n for i in (0,1,4))
            score=Score((-values[0],values[1],values[2]),v,'financially_infeasible' if v else 'feasible',('sample_lifetime_success',) if v else (),violations=(('sample_lifetime_success',v),))
        return BankAssessment(score,m,obs)


def _iid_bank(bank):
    # Require explicit generator metadata, rather than accepting constructed stress banks.
    if not isinstance(bank,PathBank): raise TypeError('typed bank required')
    m=bank.manifest
    if m.get('kind')=='constructed_not_iid' or type(m.get('seed')) is not int or not all(k in m for k in ('risk_digest','mean_policy','rng','version')):
        raise ValueError('generated IID bank required')
    return m


def validate_holdout(search,holdout):
    a,b=_iid_bank(search),_iid_bank(holdout)
    if {k:v for k,v in a.items() if k!='seed'}!={k:v for k,v in b.items() if k!='seed'} or search.end_year!=holdout.end_year:
        raise ValueError('holdout must share economic model and horizon')
    if a['seed']==b['seed']:
        raise ValueError('holdout requires independent seed')
    if {e.path.digest for e in search.entries if e.path}&{e.path.digest for e in holdout.entries if e.path}:
        raise ValueError('overlapping economic paths')


def assess_strategy(request,research_policy,bank,policy):
    _iid_bank(bank)
    fixed=FixedStrategy.prepare(request,research_policy);fixed.check_bank(bank)
    obs=tuple(RiskObservation.from_record(evaluate_path(fixed,e).record()) for e in bank.entries)
    return assess_bank(bank,obs,policy)

@dataclass(frozen=True)
class StochasticSearchResult:
    attempts: tuple[Candidate,...]
    pareto: tuple[Candidate,...]
    least_violation: tuple[Candidate,...]
    assessments: tuple[tuple[str,BankAssessment],...]
    comparison_id: str
    bank_digest: str
    budget_status: str
    history: tuple[dict,...]
    @property
    def unique_evaluations(self): return len(self.assessments)
    @property
    def path_evaluations(self): return sum(len(a.observations) for _,a in self.assessments)


def _comparison_id(q,research_policy,bank,policy):
    inputs=json.loads(q.canonical_json());inputs.pop("strategy")
    return _hash(dict(inputs=inputs,research_policy=json.loads(research_policy.model_dump_json()),bank=bank.fingerprint,threshold=policy.minimum_lifetime_success,objectives="mean_neg_wealth_tax_retirement_shortfall_v1",engine=json.loads(engine_fingerprint())["digest"]))


def optimize_stochastic(request,research_policy,bank,policy,config):
    """Only native NSGA-II and random search, explicit unique budget.
    Each new canonical candidate consumes exactly N path evaluations.
    """
    _iid_bank(bank)
    if not isinstance(config,SearchConfig) or config.algorithm not in ('nsga2','random') or config.unique_budget is None or config.constraint_mode!='strict' or config.minimum_retirement_years!=1:
        raise ValueError('stochastic search requires native/random, unique budget, strict mode and one-year minimum')
    with localcontext(DECIMAL_CONTEXT):
        from .research_readiness import inspect_readiness
        fixed=FixedStrategy.prepare(request,research_policy);fixed.check_bank(bank)
        q=fixed.request; domain=inspect_readiness(q,fixed.policy).domain
        limits=bounds(domain,config.grid);rng=Random(config.seed);cache={};attempts=[];history=[]
        if not isinstance(policy,StochasticPolicy): raise TypeError("typed stochastic policy required")
        cid=_comparison_id(q,fixed.policy,bank,policy)
        def proposal(g):
            s=decode(g,q,domain,config.grid);key=s.model_dump_json()
            if key not in cache:
                cache[key]=assess_strategy(q.model_copy(update={'strategy':s}),fixed.policy,bank,policy)
            c=Candidate(g,key,s,cache[key].score);attempts.append(c);return c
        def open_budget(): return len(cache)<config.unique_budget and len(attempts)<config.max_attempts
        def record():
            f,l=archive(attempts);history.append(dict(unique=len(cache),attempts=len(attempts),path_evaluations=len(cache)*len(bank.entries),feasible=len([a for a in cache.values() if a.score.status=='feasible']),unavailable=len([a for a in cache.values() if a.score.objectives is None]),pareto=len(f),fallback=len(l)))
        pop=[proposal(random_genes(rng,limits)) for _ in range(config.population_size)];record()
        while open_budget():
            ranks=ranking(pop)
            def tournament():
                i,j=rng.sample(range(len(pop)),2)
                return pop[i if ranks[i]<ranks[j] else j if ranks[j]<ranks[i] else rng.choice((i,j))].genes
            kids=[]
            for _ in range(config.population_size):
                if not open_budget(): break
                g=random_genes(rng,limits) if config.algorithm=='random' else offspring(rng,tournament(),tournament(),limits,config)
                kids.append(proposal(g))
            pop=environmental(pop+kids,config.population_size);record()
        f,l=archive(attempts)
        return StochasticSearchResult(tuple(attempts),f,l,tuple(cache.items()),cid,bank.fingerprint,'completed' if len(cache)==config.unique_budget else 'attempt_cap_reached',tuple(history))


def assess_holdout(request,research_policy,search_bank,holdout_bank,policy,result):
    validate_holdout(search_bank,holdout_bank)
    fixed=FixedStrategy.prepare(request,research_policy)
    if result.bank_digest!=search_bank.fingerprint or result.comparison_id!=_comparison_id(fixed.request,fixed.policy,search_bank,policy): raise ValueError('search result fixed inputs mismatch')
    # Freeze all search-front (or least-violation diagnostic) strategies, never rerank for selection.
    selected=result.pareto or result.least_violation
    return tuple((c.key,assess_strategy(request.model_copy(update={'strategy':c.strategy}),research_policy,holdout_bank,policy)) for c in selected)
