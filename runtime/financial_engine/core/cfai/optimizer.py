"""Phase 7A: mixed-domain elitist NSGA-II, restricted research only.
All scores are evaluated by the existing strict research boundary, never a surrogate.
"""
from dataclasses import dataclass
from decimal import Decimal as D, localcontext
from random import Random
from typing import Literal
from .models import Strategy
from .projection import DECIMAL_CONTEXT
from .research_readiness import canonicalize_strategy, prepare_research
from .feasibility import FeasibilityPolicy, assess_feasibility
from .ledger import cents
from .search_variants import active_loci, active_offspring, immigrant

Z=D(0); ONE=D(1)

@dataclass(frozen=True)
class SearchConfig:
    population_size:int=12
    generations:int=4 # offspring generations, after initial population
    seed:int=3373
    mutation_probability:float=1/12
    crossover_probability:float=.9
    grid:int=100
    algorithm:Literal['nsga2','random','nsga2_active','nsga2_novel','deap']='nsga2'
    constraint_mode:Literal['strict','tradeoff']='strict'
    unique_budget:int|None=None # overrides generations when set
    max_attempts:int|None=None # explicit bounded retries for unique mode
    minimum_retirement_years:int=1
    def __post_init__(self):
        if type(self.population_size)!=int or not 4<=self.population_size<=1000:raise ValueError('population size 4..1000')
        if type(self.generations)!=int or not 0<=self.generations<=1000:raise ValueError('generations 0..1000')
        if type(self.seed)!=int or not 0<=self.seed<2**63:raise ValueError('invalid seed')
        if not 0<=self.mutation_probability<=1 or not 0<=self.crossover_probability<=1:raise ValueError('invalid probabilities')
        if type(self.grid)!=int or not 2<=self.grid<=1000:raise ValueError('grid 2..1000')
        if self.algorithm not in ('nsga2','random','nsga2_active','nsga2_novel','deap') or self.constraint_mode not in ('strict','tradeoff'):raise ValueError('invalid mode')
        if type(self.minimum_retirement_years)!=int or not 1<=self.minimum_retirement_years<=78:raise ValueError('invalid retirement duration')
        if self.unique_budget is None:
            if self.max_attempts is not None:raise ValueError('max_attempts requires unique_budget')
        elif (type(self.unique_budget)!=int or not self.population_size<=self.unique_budget<=1000000
              or type(self.max_attempts)!=int or not self.unique_budget<=self.max_attempts<=1000000):
            raise ValueError('unique mode requires population_size <= unique_budget <= max_attempts <= 1000000')

@dataclass(frozen=True)
class Score:
    objectives:tuple[D,D,D]|None
    violation:D|None
    status:str
    reasons:tuple[str,...]=()
    evaluation_id:str|None=None
    violations:tuple[tuple[str,D],...]=()
    retirement_years:int|None=None
    message:str|None=None
    def __post_init__(self):
        if self.objectives is None:
            if self.violation is not None:raise ValueError('unavailable objective must not have numeric violation')
        elif (len(self.objectives)!=3 or any(not isinstance(x,D) or not x.is_finite() for x in self.objectives)
              or not isinstance(self.violation,D) or not self.violation.is_finite() or self.violation<0):
            raise ValueError('three finite Decimal objectives and nonnegative finite violation required')

@dataclass(frozen=True)
class Candidate:
    genes:tuple[int,...]
    key:str
    strategy:Strategy
    score:Score

@dataclass(frozen=True)
class SearchResult:
    config:SearchConfig
    attempts:tuple[Candidate,...]
    final_population:tuple[Candidate,...]
    pareto:tuple[Candidate,...] # feasible only, over all evaluated unique points
    least_violation:tuple[Candidate,...] # diagnostic only, if no feasible point
    history:tuple[dict,...]
    unique_evaluations:int
    cache_hits:int
    comparison_id:str|None
    policy:FeasibilityPolicy
    normalization:D
    budget_status:str="completed"


def dominates(a:Score,b:Score):
    """Deb constraint dominance: scored > unavailable; feasible > infeasible;
    lesser normalized violation dominates; equal violation uses Pareto comparison.
    No made-up objective vector or numerical penalty for coverage failure.
    """
    if a.objectives is None:return False
    if b.objectives is None:return True
    if a.violation is None or b.violation is None:raise ValueError('scored candidate without constraint violation')
    if a.violation!=b.violation:return a.violation<b.violation
    return all(x<=y for x,y in zip(a.objectives,b.objectives)) and any(x<y for x,y in zip(a.objectives,b.objectives))


def fronts(items):
    """Fast non-dominated sorting (quadratic pairwise comparisons). Indices, stable tie order."""
    n=len(items);out=[];edges=[[] for _ in items];counts=[0]*n
    for i in range(n):
        for j in range(i+1,n):
            if dominates(items[i].score,items[j].score):edges[i].append(j);counts[j]+=1
            elif dominates(items[j].score,items[i].score):edges[j].append(i);counts[i]+=1
    f=[i for i,c in enumerate(counts) if not c]
    while f:
        out.append(f);nxt=[]
        for i in f:
            for j in edges[i]:
                counts[j]-=1
                if counts[j]==0:nxt.append(j)
        f=sorted(nxt)
    if sum(map(len,out))!=n:raise ArithmeticError('dominance cycle')
    return out


def crowding(items,front):
    """Normalized objective-space crowding, constant axes contribute nothing.
    Coverage-only fronts have no meaningful distance.
    """
    dist={i:Z for i in front}
    if not front or items[front[0]].score.objectives is None:return dist
    if len(front)<=2:return {i:D('Infinity') for i in front}
    for k in range(3):
        order=sorted(front,key=lambda i:(items[i].score.objectives[k],i));lo=items[order[0]].score.objectives[k];hi=items[order[-1]].score.objectives[k]
        if hi==lo:continue
        dist[order[0]]=dist[order[-1]]=D('Infinity')
        for j in range(1,len(order)-1):
            dist[order[j]]+=(items[order[j+1]].score.objectives[k]-items[order[j-1]].score.objectives[k])/(hi-lo)
    return dist


def ranking(items):
    return {i:(rank,-d) for rank,f in enumerate(fronts(items)) for i,d in crowding(items,f).items()}


def environmental(items,n):
    # Canonical duplicates do not crowd out distinct candidates; if fewer than n
    # unique strategies exist, retain duplicates only to keep population size.
    unique=list(_unique_candidates(items).values())
    ranks=ranking(unique);chosen=[unique[i] for i in sorted(range(len(unique)),key=lambda i:(ranks[i],i))[:n]]
    if len(chosen)<n:chosen.extend(items[i%len(items)] for i in range(n-len(chosen)))
    return chosen


def bounds(domain,grid):return (len(domain.age_tuples)-1,grid,grid,grid,grid,grid,len(domain.withdrawal_policies)-1,grid,grid,grid,grid,grid)


def decode(genes,request,domain,grid):
    if len(genes)!=12 or any(type(g)!=int or not 0<=g<=b for g,b in zip(genes,bounds(domain,grid))):raise ValueError('invalid chromosome')
    r,c,o=domain.age_tuples[genes[0]];v=[D(g)/D(grid) for g in genes];rr,tf,fh=v[1:4]
    rr=rr if domain.rrsp_active else Z;fh=fh if domain.fhsa_active else Z
    total=rr+tf+fh
    if total>ONE:
        rr=(rr/total).quantize(D('.000001'),rounding='ROUND_DOWN');tf=(tf/total).quantize(D('.000001'),rounding='ROUND_DOWN');fh=(fh/total).quantize(D('.000001'),rounding='ROUND_DOWN')
    equity=lambda x:domain.equity_min+(domain.equity_max-domain.equity_min)*x
    start=max(2026-request.client_profile.birth_year,r);end=start+1+genes[11]*(96-start-1)//grid
    s=Strategy(retirement_age=r,cpp_age=c,oas_age=o,rrsp_share=rr,tfsa_share=tf,fhsa_share=fh,equity_working=equity(v[4]),equity_retired=equity(v[5]),withdrawal_policy=domain.withdrawal_policies[genes[6]],taxable_surplus_share=v[7],debt_surplus_share=v[8] if domain.debt_active else Z,retirement_draw_real=cents(v[9]*domain.retirement_draw_max_real),fhsa_rrsp_transfer_target=cents(v[10]*domain.fhsa_transfer_max) if domain.fhsa_active else Z,retirement_draw_end_age=end)
    return canonicalize_strategy(request.model_copy(update={'strategy':s}),domain)


def random_genes(rng,b):return tuple(rng.randint(0,x) for x in b)


def offspring(rng,a,b,limits,config):
    g=list(a)
    if rng.random()<config.crossover_probability:
        for j in range(len(g)):
            if rng.random()<.5:g[j]=b[j]
    for j,limit in enumerate(limits):
        if rng.random()<config.mutation_probability:g[j]=rng.randint(0,limit)
    return tuple(g)


def _unique_candidates(items):
    unique={}
    for c in items:unique.setdefault(c.key,c)
    return unique


def archive(items):
    unique=list(_unique_candidates(items).values());valid=[c for c in unique if c.score.objectives is not None]
    feasible=[c for c in valid if c.score.violation==0]
    pool=feasible or valid
    if pool and not feasible:
        minimum=min(c.score.violation for c in pool)
        pool=[c for c in pool if c.score.violation==minimum]
    # Only the first front is needed here, not every dominated layer.
    front=tuple(c for c in pool if not any(dominates(d.score,c.score) for d in pool))
    return (front,()) if feasible else ((),front)


def optimize(request,policy,config=SearchConfig()):
    with localcontext(DECIMAL_CONTEXT):return _optimize(request,policy,config)


def _optimize(request,policy,config):
    prepared=prepare_research(request,policy);report=prepared.report
    if not report.ready:raise ValueError(f'client not ready: {report.issues}')
    domain=report.domain;limits=bounds(domain,config.grid);rng=Random(config.seed);cache={};attempts=[];history=[];comparison_id=None
    active=active_loci(request,domain,limits) if config.algorithm in ('nsga2_active','nsga2_novel') else ()
    external=None
    if config.algorithm=='deap':
        from .deap_search import DeapOperators
        external=DeapOperators()
    immigrant_proposals=0
    duplicate_pending=False
    feasibility=FeasibilityPolicy(require_retirement_expenses=config.constraint_mode=='strict',minimum_retirement_years=config.minimum_retirement_years)
    p=request.client_profile;scale=max(ONE,(p.annual_essential_expenses+p.annual_discretionary_expenses+p.retirement_expenses)*D(96-(2026-p.birth_year)))
    def eval_genes(g):
        nonlocal comparison_id
        s=decode(g,request,domain,config.grid);key=s.model_dump_json()
        if key not in cache:
            res=prepared.evaluate(request.model_copy(update={'strategy':s}));f=assess_feasibility(res.evaluation,feasibility)
            if res.manifest:
                cid=res.manifest['research_comparison_id']
                if comparison_id is not None and cid!=comparison_id:raise ArithmeticError('inconsistent fixed inputs')
                comparison_id=cid
            violation=sum((amount/(D(78) if name=='retirement_years' else scale) for name,amount in f.violations),Z) if f.objectives is not None else None
            result=res.evaluation.result
            cache[key]=Score(f.objectives,violation,f.status,f.reasons,result.manifest['evaluation_id'] if result else None,f.violations,result.objectives.retirement_years if result and result.objectives else None,res.evaluation.message or (result.terminal_reason if result else None))
        c=Candidate(g,key,s,cache[key]);attempts.append(c);return c
    def record(generation,pop):
        front,fallback=archive(attempts);history.append(dict(generation=generation,attempts=len(attempts),unique_evaluations=len(cache),feasible_unique=sum(s.status=='feasible' for s in cache.values()),coverage_or_objective_unavailable=sum(s.objectives is None for s in cache.values()),archive_size=len(front),fallback_size=len(fallback),population_feasible=sum(c.score.status=='feasible' for c in pop)))
    pop=[eval_genes(random_genes(rng,limits)) for _ in range(config.population_size)];record(0,pop)
    gen=0
    def budget_open():
        if config.unique_budget is None:return gen<config.generations
        return len(cache)<config.unique_budget and len(attempts)<config.max_attempts
    while budget_open():
        gen+=1
        rank=external.ranking(pop) if external else ranking(pop)
        def tournament():
            i,j=rng.sample(range(len(pop)),2);return pop[i if rank[i]<rank[j] else j if rank[j]<rank[i] else rng.choice((i,j))].genes
        kids=[]
        for _ in range(config.population_size):
            if config.unique_budget is not None and not budget_open():break
            if config.algorithm=='random':
                g=random_genes(rng,limits)
            elif config.algorithm=='nsga2_novel' and duplicate_pending:
                g=immigrant(rng,limits,active);immigrant_proposals+=1
            elif config.algorithm in ('nsga2_active','nsga2_novel'):
                g=active_offspring(rng,tournament(),tournament(),limits,config,active)
            elif external:
                g=external.offspring(rng,tournament(),tournament(),limits,config)
            else:
                g=offspring(rng,tournament(),tournament(),limits,config)
            before=len(cache);kids.append(eval_genes(g));duplicate_pending=len(cache)==before
        pop=(external.environmental(pop+kids,config.population_size) if external else environmental(pop+kids,config.population_size));record(gen,pop)
        if config.algorithm=='nsga2_novel':history[-1]['immigrant_proposals']=immigrant_proposals
    front,fallback=archive(attempts)
    return SearchResult(config,tuple(attempts),tuple(pop),front,fallback,tuple(history),len(cache),len(attempts)-len(cache),comparison_id,feasibility,scale,'attempt_cap_reached' if config.unique_budget is not None and len(cache)<config.unique_budget else 'completed')


def hypervolume3(points,reference):
    """Exact union of dominated boxes for 3 minimization objectives. Fixed reference.
    Points outside reference rejected rather than silently truncated.
    """
    reference=tuple(reference);points=tuple(tuple(p) for p in points)
    finite=lambda x: type(x)==int or isinstance(x,D) and x.is_finite()
    if len(reference)!=3 or not all(map(finite,reference)) or any(len(p)!=3 or not all(map(finite,p)) or any(x>r for x,r in zip(p,reference)) for p in points):raise ValueError('invalid reference or objective')
    pts=list(set(points));xs=sorted(set([p[0] for p in pts]+[reference[0]]));vol=Z
    for lo,hi in zip(xs,xs[1:]):
        active=[p for p in pts if p[0]<=lo];ys=sorted(set([p[1] for p in active]+[reference[1]]));area=Z
        for y0,y1 in zip(ys,ys[1:]):
            zs=[p[2] for p in active if p[1]<=y0]
            if zs:area+=(y1-y0)*(reference[2]-min(zs))
        vol+=(hi-lo)*area
    return vol
