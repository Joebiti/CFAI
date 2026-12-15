"""Release C integrated search. Research pilot, not a suitability determination.
All objectives are obtained from the actual B.1 household evaluator. No surrogate.
"""
from dataclasses import dataclass, asdict, replace
from decimal import Decimal as D, ROUND_DOWN
from random import Random
from time import perf_counter
from typing import Literal
from cfai.projection import _hash
from cfai.optimizer import Score, Candidate, ranking, environmental, archive, random_genes, offspring
from .release_a import Z, ONE, Shares, OpeningShares, GICTerms, BASE_ASSETS, REGISTRY, EXTRA
from .preferences import capacity, eligibility
from .financing_b import FinancingPolicy, CreditPlan, validate_plan
from .registered_gic_b1 import ReadinessPlan, RegisteredGICPolicy
from .calibration_b1 import calibration
from .portfolio import Builder
from .paths_c import evaluate_bank_c, aggregate_c, OutcomeC
from .risk_b1 import lower_tail, wilson_lower
from .scenarios_b1 import Bank, build_bank

ACCOUNTS=('taxable','rrsp','tfsa','fhsa','rrif')
ANNUAL=('rrsp','tfsa','fhsa','taxable','gic','property','debt','cash')
OPEN=('taxable','gic','property','cash')
GRID=100
@dataclass(frozen=True)
class Settings:
    population_size:int=8
    generations:int=2
    search_paths:int=16
    refine_paths:int=32
    holdout_paths:int=64
    finalists:int=6
    seed:int=3373
    bank_seed:int=321
    grid:int=20
    mutation_probability:float=.05
    crossover_probability:float=.9
    method:Literal['native','random','hybrid']='native'
    def __post_init__(self):
        for k,lo,hi in [('population_size',4,1000),('generations',0,1000),('search_paths',1,100000),('refine_paths',1,100000),('holdout_paths',1,100000),('finalists',1,100),('seed',0,2**63-1),('bank_seed',0,2**63-1),('grid',2,100)]:
            v=getattr(self,k)
            if type(v)!=int or not lo<=v<=hi:raise ValueError(f'invalid {k}')
        if self.search_paths>self.refine_paths or self.method not in ('native','random','hybrid') or not 0<=self.mutation_probability<=1 or not 0<=self.crossover_probability<=1:raise ValueError('invalid search settings')

@dataclass(frozen=True)
class PolicyCandidate:
    target:dict
    registered:dict
    plan:ReadinessPlan
    @property
    def payload(self):return dict(target=self.target,registered=self.registered,plan=self.plan.model_dump(mode='json'))
    @property
    def key(self):return _hash(self.payload)


def units(values,keys,total=GRID):
    """Exact integer largest remainder; last option is safe fallback."""
    s=sum(values)
    if not s:return dict(zip(keys,[0]*(len(keys)-1)+[total]))
    raw=[D(v)*total/D(s) for v in values];out=[int(v) for v in raw]
    for i in sorted(range(len(keys)),key=lambda j:(-(raw[j]-out[j]),j))[:total-sum(out)]:out[i]+=1
    return dict(zip(keys,out))

def shares(values,keys):return {k:D(v)/GRID for k,v in units(values,keys).items()}

class Decoder:
    def __init__(self,q,base,pilot,spec,grid=20):
        self.q=q;self.base=base;self.pilot=pilot;self.spec=spec;self.grid=grid
        self.cap=capacity(q);self.e=eligibility(q);self.pref=q.preferences
        self.ids=tuple(k for k in BASE_ASSETS if self.e['opportunities'][k]['status']=='explore')
        self.safe=tuple(k for k in self.ids if not REGISTRY[k].equity_like)
        if not self.safe:raise ValueError('research search requires eligible liquid non-equity fallback')
        self.names=tuple('annual_'+k for k in ANNUAL)+tuple('opening_'+k for k in OPEN)+tuple(f'{a}_{k}' for a in ACCOUNTS for k in self.ids)+tuple('registered_gic_'+a for a in ACCOUNTS[1:])+('gic_term','rebalance','late_defensive','late_debt','credit_fraction','credit_timing','credit_repayment','rental_toggle','rental_timing','rental_mortgage_fraction')
        self.limits=(grid,)*len(self.names)
        p=q.retirement.source.client_profile;acc=p.accounts
        self.fhsa=bool((acc.fhsa_open_year is not None and not acc.fhsa_closed and not acc.fhsa_contributions_blocked) or (acc.fhsa_open_year is None and p.fhsa_eligible is True and not p.residence)) and 2026-p.birth_year<=71
        self.credit=self.e['secured_credit']['status']=='conditional' and 'taxable' in self.pref.permitted_accounts and bool(self.pref.secured_credit and self.pref.secured_credit.client_max_new_draw)
        self.rental=self.e['opportunities']['INV12']['status']=='conditional' and pilot.financing.rental is not None
    def weights(self,vals):
        u=units(vals,self.ids);cap=int(self.cap['maximum_equity_like_weight']*GRID);single=int(self.cap['maximum_single_equity_like_weight']*GRID)
        eq=[k for k in self.ids if REGISTRY[k].equity_like]
        for k in eq:u[k]=min(u[k],single)
        excess=max(0,sum(u[k] for k in eq)-cap)
        for k in sorted(eq,key=lambda k:(-u[k],k)):
            n=min(excess,u[k]);u[k]-=n;excess-=n
        u[self.safe[0]]+=GRID-sum(u.values())
        return {k:D(v)/GRID for k,v in u.items() if v}
    def decode(self,genes):
        if len(genes)!=len(self.names) or any(type(g)!=int or not 0<=g<=self.grid for g in genes):raise ValueError('invalid integrated chromosome')
        g=dict(zip(self.names,genes));pref=self.pref;grid=self.grid;last=self.q.retirement.last_year
        def v(k):return D(g[k])/grid
        def year(k):return 2026+int(v(k)*(last-2026))
        allowed=set(pref.permitted_accounts);gic='INV02' in pref.permitted_opportunities
        rent=self.rental and g['rental_toggle']>grid//2
        def permitted(k):
            if k in ('rrsp','tfsa','fhsa','taxable'):
                return k in allowed and (k!='fhsa' or self.fhsa) and (k!='rrsp' or 2026-self.q.retirement.source.client_profile.birth_year<=71)
            if k=='gic':return gic and 'taxable' in allowed
            if k=='property':return rent and self.e['opportunities']['INV13']['status']=='conditional'
            if k=='debt':return self.e['opportunities']['INV14']['status']=='conditional'
            return True
        annual=Shares(**shares([g['annual_'+k] if permitted(k) else 0 for k in ANNUAL],ANNUAL))
        opening=OpeningShares(**shares([g['opening_'+k] if permitted(k) else 0 for k in OPEN],OPEN))
        targets={a:self.weights([g[f'{a}_{k}'] for k in self.ids]) for a in ACCOUNTS}
        term=(1,3,5)[min(2,g['gic_term']*3//(grid+1))]
        terms=GICTerms(term_years=term,annual_rate=D('.0252'),source='Research opening quote replaced by common scenario rate')
        purchase={a:(v('registered_gic_'+a)*D('.25')).quantize(D('.0001')) for a in ACCOUNTS[1:] if gic and a in allowed and g['registered_gic_'+a]}
        credit=None
        if self.credit and g['credit_fraction']>grid//4:
            facility=pref.secured_credit;draw=(facility.client_max_new_draw*v('credit_fraction')).quantize(D('.01'),rounding=ROUND_DOWN)
            if draw:
                # Deductibility must be supported by all selected assets; B.1 checks actual distribution yields.
                credit=CreditPlan(draw_year=year('credit_timing'),draw=draw,annual_principal_payment=(draw*v('credit_repayment')/5).quantize(D('.01')),income_purpose_confirmed=True,source='Frozen fictional confirmed facility; restricted income-purpose investment')
        rental=None
        if rent:
            t=pref.property_opportunity;requested=(t.maximum_mortgage*v('rental_mortgage_fraction')).quantize(D('.01'),rounding=ROUND_DOWN)
            rental=self.pilot.financing.rental.model_copy(update={'earliest_year':year('rental_timing'),'mortgage_requested':requested,'appreciation':self.spec.rental_forward_appreciation})
        late=max(2027,last-4);by={};tw={};rw={}
        if late<=last and (g['late_defensive'] or g['late_debt']):
            # A fixed, nonanticipative final-five-working-year glide policy.
            d=annual.model_dump();move=(d['taxable']*v('late_debt')).quantize(D('.01'),rounding=ROUND_DOWN) if permitted('debt') else Z;d['taxable']-=move;d['debt']+=move
            def glide(w):
                out=dict(w);moved=Z
                for k in list(out):
                    if REGISTRY[k].equity_like:
                        x=(out[k]*v('late_defensive')).quantize(D('.01'),rounding=ROUND_DOWN);out[k]-=x;moved+=x
                out[self.safe[0]]=out.get(self.safe[0],Z)+moved
                return {k:x for k,x in out.items() if x}
            for y in range(late,last+1):
                by[y]=Shares(**d);tw[y]=glide(targets['taxable']);rw[y]={a:glide(targets[a]) for a in ACCOUNTS[1:]}
        f=self.base.financing.model_copy(update={'credit':credit,'rental':rental,'conditions':{}})
        p=ReadinessPlan(annual=annual,opening=opening,by_year=by,taxable_targets_by_year=tw,registered_targets_by_year=rw,opening_gics=self.base.opening_gics,gic_terms=terms,rebalance=g['rebalance']>grid//2,financing=f,registered_gics=RegisteredGICPolicy(opening=self.base.registered_gics.opening,purchase_shares=purchase,terms=terms))
        validate_plan(self.q,p)
        return PolicyCandidate(targets['taxable'],{a:targets[a] for a in ACCOUNTS[1:]},p)
    def hybrid_seeds(self,rng,count):
        b=Builder(self.q,calibration(self.q,self.base),n=128,seed=3373)
        weights=[b.min_variance(),b.linear(-b.mu),b.min_cvar()]
        out=[]
        for i in range(count):
            g=list(random_genes(rng,self.limits));w=weights[i%len(weights)]
            for a in ACCOUNTS:
                for k,x in zip(b.ids,w):g[self.names.index(f'{a}_{k}')]=min(self.grid,max(0,round(float(x)*self.grid)))
            out.append(tuple(g))
        return out


def score(report):
    if report['objective_vector'] is None:return Score(None,None,'unsupported',('incomplete_scenario_coverage',))
    violation=max(Z,report['minimum_success']-report['policy_success_rate'])
    return Score(tuple(report['objective_vector']),violation,'feasible' if not violation else 'financially_infeasible')

class Evaluator:
    """Cache complete path outcomes by policy and immutable bank prefix identity."""
    def __init__(self,q,opening,bank):
        self.q=q;self.opening=opening;self.bank=bank;self.cache={};self.calls=0;self.hits=0;self.digests={}
    def run(self,c,n):
        if not 1<=n<=len(self.bank.paths):raise ValueError('invalid bank prefix')
        key=c.key;rows=self.cache.setdefault(key,[])
        if len(rows)<n:
            sub=replace(self.bank,paths=self.bank.paths[len(rows):n]);r=evaluate_bank_c(self.q,self.opening,c.target,c.registered,c.plan,sub);rows.extend(OutcomeC(**x) for x in r['outcomes']);self.calls+=len(sub.paths)
        else:self.hits+=1
        if n not in self.digests:self.digests[n]=replace(self.bank,paths=self.bank.paths[:n]).digest
        return aggregate_c(rows[:n],expected_ids=tuple(p.id for p in self.bank.paths[:n]),target=self.q.retirement.wealth_target_real,minimum_success=capacity(self.q)['minimum_path_success'],bank_digest=self.digests[n],bank_label=self.bank.label)


def behavior_key(report):
    # Exact pathwise financial and execution summaries, not just mean wealth.
    return _hash(report['outcomes'])

def distinct(items,reports):
    seen=set();out=[]
    for c in items:
        key=behavior_key(reports[c.key])
        if key not in seen:seen.add(key);out.append(c)
    return out

def shortlist(items,reports,n):
    f,least=archive(items);pool=distinct(f or least,reports)
    if not pool:return []
    # Objective extremes first, then normalized distance to ideal, then crowding.
    lo=[min(c.score.objectives[k] for c in pool) for k in range(3)];hi=[max(c.score.objectives[k] for c in pool) for k in range(3)]
    def balance(c):return sum(((x-l)/(h-l))**2 if h>l else Z for x,l,h in zip(c.score.objectives,lo,hi))
    order=[min(pool,key=lambda c:(c.score.objectives[k],c.key)) for k in range(3)]+[min(pool,key=lambda c:(balance(c),c.key))]
    order+=sorted(pool,key=lambda c:(balance(c),c.key));out=[]
    for c in order:
        if c.key not in {x.key for x in out}:out.append(c)
    return out[:n]

def search(q,opening,target,registered,base,pilot,spec,settings=Settings(),*,progress=None):
    start=perf_counter();d=Decoder(q,base,pilot,spec,settings.grid);rng=Random(settings.seed)
    bank=build_bank(q,spec,seed=settings.bank_seed,paths=settings.refine_paths,label='release_c_search');ev=Evaluator(q,opening,bank)
    reports={};policies={};attempts=[];history=[]
    def propose(genes):
        c=d.decode(genes);key=c.key;policies[key]=c
        if key not in reports:reports[key]=ev.run(c,settings.search_paths)
        candidate=Candidate(genes,key,c,score(reports[key]));attempts.append(candidate);return candidate
    initial=d.hybrid_seeds(rng,min(3,settings.population_size)) if settings.method=='hybrid' else []
    initial+= [random_genes(rng,d.limits) for _ in range(settings.population_size-len(initial))]
    # The same first non-financing control is present in all method populations.
    control=list(random_genes(Random(settings.seed+1),d.limits))
    for k in ('credit_fraction','rental_toggle'):control[d.names.index(k)]=0
    initial[-1]=tuple(control)
    pop=[propose(g) for g in initial]
    def record(gen):
        f,l=archive(attempts);row=dict(generation=gen,attempts=len(attempts),unique=len(reports),path_evaluations=ev.calls,feasible_front=len(f),unsupported=sum(v['objective_vector'] is None for v in reports.values()));history.append(row)
        if progress:progress(row)
    record(0)
    for gen in range(1,settings.generations+1):
        ranks=ranking(pop)
        def tournament():
            i,j=rng.sample(range(len(pop)),2);return pop[i if ranks[i]<ranks[j] else j if ranks[j]<ranks[i] else rng.choice((i,j))].genes
        kids=[propose(random_genes(rng,d.limits) if settings.method=='random' else offspring(rng,tournament(),tournament(),d.limits,settings)) for _ in range(settings.population_size)]
        pop=environmental(pop+kids,settings.population_size);record(gen)
    # Refine a frozen shortlist of search-front candidates; include baseline separately.
    first=shortlist(attempts,reports,settings.finalists*2)
    refined=[];rr={}
    for c in first:
        r=ev.run(policies[c.key],settings.refine_paths);rr[c.key]=r;refined.append(replace(c,score=score(r)))
    baseline=PolicyCandidate(target,registered,base);br=ev.run(baseline,settings.refine_paths)
    rr[baseline.key]=br
    comparison=refined+[Candidate((),baseline.key,baseline,score(br))]
    chosen=shortlist(comparison,rr,settings.finalists+1)[:settings.finalists+1]
    chosen=[c for c in chosen if c.key!=baseline.key][:settings.finalists]
    # Selection frozen BEFORE generating independent holdout. No reselection or tuning from holdout.
    selected=[baseline]+[policies[c.key] for c in chosen if c.key!=baseline.key]
    frozen=[c.key for c in selected];hold=build_bank(q,spec,seed=settings.bank_seed,paths=settings.holdout_paths,label='release_c_holdout');he=Evaluator(q,opening,hold)
    final=[]
    for i,c in enumerate(selected):
        r=he.run(c,settings.holdout_paths);ref=br if i==0 else rr[c.key]
        from scipy.stats import beta
        successes=r['confirmed_successes'];n=r['expected_paths'];alpha=.05/len(selected)
        simultaneous=float(beta.ppf(alpha,successes,n-successes+1)) if successes else 0.
        met=bool(ref.get('search_feasible',False) and r['unsupported_paths']==0 and r.get('confidence_threshold_met',False) and D(str(simultaneous))>=r['minimum_success'])
        final.append(dict(role='baseline' if i==0 else 'search_alternative' if ref.get('search_feasible',False) else 'least_violation_diagnostic',key=c.key,policy=c.payload,refined=ref,holdout=r,holdout_threshold_met=met,simultaneous_exact_lower_95=simultaneous,validation_scope='pointwise Wilson plus Bonferroni exact lower bound across frozen candidates within this run; not suitability; no across-method simultaneous guarantee'))
    from .diagnostics_c import first_year_risk,paired_delta
    for item,c in zip(final,selected):
        item['target_risk']=first_year_risk(hold,c)
        item['paired_baseline_comparison']=paired_delta(final[0]['holdout'],item['holdout'])
    accepted=[r for r in final[1:] if r['role']=='search_alternative' and r['holdout_threshold_met']];f,l=archive(comparison)
    return dict(version='release_c_v1',scope='research search; finite budgets; independent bank pointwise validation; no personal advice',settings=asdict(settings),gene_names=d.names,history=history,search_bank=bank.manifest,search_bank_digest=bank.digest,holdout_bank=hold.manifest,holdout_bank_digest=hold.digest,selected_before_holdout=frozen,selection_digest=_hash(frozen),refined_feasible_front=[c.key for c in f],refined_least_violation=[c.key for c in l],status='holdout_threshold_met_for_alternative' if accepted else 'no_alternative_validated_at_required_threshold',search_attempts=[dict(genes=c.genes,key=c.key) for c in attempts],search_candidates=[dict(key=k,policy=policies[k].payload,report=r) for k,r in reports.items()],refined_candidates=[dict(key=c.key,report=rr[c.key]) for c in comparison],final=final,search_path_evaluations=ev.calls,holdout_path_evaluations=he.calls,cache_hits=len(attempts)-len(reports)+ev.hits,elapsed_seconds=perf_counter()-start)
