"""Experimental C.1 optimizer; frozen Release C remains unchanged."""
from .search_c import *
from cfai.projection import _hash, _canonical
from .paths_c3 import OutcomeC1,evaluate_bank_c3,aggregate_c
from .research_c1 import Reference,history_row,practical_shortlist,risk_dimensions,independent_comparison
from .scenarios_c3 import bank_for

class DecoderC1(Decoder):
    def __init__(self,q,base,pilot,spec,grid=20,*,extras=None,variant='active_grouped'):
        if variant not in ('full','active_grouped'):raise ValueError('invalid variant')
        if not q.preferences.confirmed or q.preferences.investment_style=='active':raise ValueError('confirmed passive/no-preference required')
        super().__init__(q,base,pilot,spec,grid);self.extras=extras or {};self.variant=variant
        if self.extras:
            if not set(self.extras)<=set(EXTRA)&set(q.preferences.permitted_opportunities):raise ValueError('extra asset permission required')
            self.e=eligibility(q,tuple(BASE_ASSETS)+tuple(self.extras));self.ids=tuple(k for k in tuple(BASE_ASSETS)+tuple(self.extras) if self.e['opportunities'][k]['status']=='explore');self.safe=tuple(k for k in self.ids if not REGISTRY[k].equity_like)
            self.base=base.model_copy(update={'extra_assets':self.extras,'acknowledge_provisional_calibration':True})
            self.names=tuple('annual_'+k for k in ANNUAL)+tuple('opening_'+k for k in OPEN)+tuple(f'{a}_{k}' for a in ACCOUNTS for k in self.ids)+tuple('registered_gic_'+a for a in ACCOUNTS[1:])+('gic_term','rebalance','late_defensive','late_debt','credit_fraction','credit_timing','credit_repayment','rental_toggle','rental_timing','rental_mortgage_fraction')
        inactive=set();allowed=set(self.pref.permitted_accounts);gic='INV02' in self.pref.permitted_opportunities
        if not self.credit:inactive.update(k for k in self.names if k.startswith('credit_'))
        if not self.rental:inactive.update(k for k in self.names if k.startswith('rental_') or k in ('annual_property','opening_property'))
        if not self.fhsa:inactive.add('annual_fhsa')
        if 'rrsp' not in allowed or 2026-q.retirement.source.client_profile.birth_year>71:inactive.add('annual_rrsp')
        for k in ('tfsa','fhsa','taxable'):
            if k not in allowed:inactive.add('annual_'+k)
        if 'taxable' not in allowed:inactive.update(('opening_taxable','annual_gic','opening_gic'))
        if not gic:inactive.update(k for k in self.names if 'gic' in k)
        for k in ACCOUNTS[1:]:
            if k not in allowed:inactive.add('registered_gic_'+k)
        if self.e['opportunities']['INV14']['status']!='conditional':inactive.update(('annual_debt','late_debt'))
        if q.retirement.last_year==2026:inactive.update(('late_debt','late_defensive','credit_timing','rental_timing'))
        if variant=='full':inactive.clear()
        self.limits=tuple(0 if k in inactive else grid for k in self.names);self.active_names=tuple(k for k,v in zip(self.names,self.limits) if v)
        # Keep the full serialized genome for replay compatibility; zeroed loci
        # are not evolved. Only remove provably inactive decisions.
        self.groups=[]
        for prefix in ('annual_','opening_','taxable_INV','rrsp_INV','tfsa_INV','fhsa_INV','rrif_INV','registered_gic_','credit_','rental_'):
            group=tuple(i for i,k in enumerate(self.names) if k.startswith(prefix) and self.limits[i]);
            if group:self.groups.append(group)
        rest=tuple(i for i,v in enumerate(self.limits) if v and not any(i in g for g in self.groups))
        if rest:self.groups.append(rest)
    def canonical_genes(self,genes):
        if len(genes)!=len(self.names) or any(type(x)!=int or not 0<=x<=self.grid for x in genes):raise ValueError('invalid chromosome')
        return tuple(x if lim else 0 for x,lim in zip(genes,self.limits))
    def decode(self,genes):
        c=super().decode(self.canonical_genes(genes))
        if self.extras:c=replace(c,plan=c.plan.model_copy(update={'extra_assets':self.extras,'acknowledge_provisional_calibration':True}))
        return c
    def child(self,rng,a,b,settings):
        if self.variant=='full':return offspring(rng,a,b,self.limits,settings)
        g=list(a)
        if rng.random()<settings.crossover_probability:
            for group in self.groups:
                if rng.random()<.5:
                    for i in group:g[i]=b[i]
        # One group mutation with probability adjusted to expected active-locus mutations.
        if self.groups and rng.random()<1-(1-settings.mutation_probability)**len(self.active_names):
            group=rng.choice(self.groups);i=rng.choice(group);g[i]=rng.randint(0,self.grid)
            if len(group)>1 and rng.random()<.5:
                j=rng.choice(tuple(x for x in group if x!=i));g[j]=rng.randint(0,self.grid)
        return self.canonical_genes(tuple(g))

class EvaluatorC3(Evaluator):
    def __init__(self,q,opening,bank,cost_bps=0):
        super().__init__(q,opening,bank)
        if type(cost_bps)!=int or not 0<=cost_bps<=100:raise ValueError('invalid cost bps')
        self.cost_bps=cost_bps
    def run(self,c,n):
        if not 1<=n<=len(self.bank.paths):raise ValueError('invalid prefix')
        rows=self.cache.setdefault(c.key,[])
        if len(rows)<n:
            sub=replace(self.bank,paths=self.bank.paths[len(rows):n]);r=evaluate_bank_c3(self.q,self.opening,c.target,c.registered,c.plan,sub,cost_bps=self.cost_bps,extended_costs=True);rows.extend(OutcomeC1(**x) for x in r['outcomes']);self.calls+=len(sub.paths)
        else:self.hits+=1
        if n not in self.digests:self.digests[n]=replace(self.bank,paths=self.bank.paths[:n]).digest
        return aggregate_c(rows[:n],expected_ids=tuple(p.id for p in self.bank.paths[:n]),target=self.q.retirement.wealth_target_real,minimum_success=capacity(self.q)['minimum_path_success'],bank_digest=self.digests[n],bank_label=self.bank.label)

def search_c3(q,opening,target,registered,base,pilot,spec,settings=Settings(),*,progress=None,variant="active_grouped",extras=None,cost_bps=0,bank_model="baseline",reference=None,checkpoint=None,resume_state=None):
    if settings.finalists>3:raise ValueError("C.3 allows at most three alternatives")
    start=perf_counter();d=DecoderC1(q,base,pilot,spec,settings.grid,extras=extras,variant=variant);rng=Random(settings.seed);reference=reference or Reference.for_case(q)
    bank=bank_for(q,spec,seed=settings.bank_seed,paths=settings.refine_paths,label='release_c3_search_v1',model=bank_model);ev=EvaluatorC3(q,opening,bank,cost_bps)
    reports={};policies={};attempts=[];history=[]
    def propose(genes):
        genes=d.canonical_genes(genes);c=d.decode(genes);key=c.key;policies[key]=c
        if key not in reports:reports[key]=ev.run(c,settings.search_paths)
        candidate=Candidate(genes,key,c,score(reports[key]));attempts.append(candidate)
        if progress:progress(dict(stage='search',attempts=len(attempts),total_attempts=settings.population_size*(settings.generations+1),path_evaluations=ev.calls))
        return candidate
    resume_elapsed=0.0
    identity=_hash(dict(q=q.model_dump(mode='json'),opening={k:asdict(v) for k,v in opening.items()},baseline=PolicyCandidate(target,registered,base).payload,pilot=pilot.model_dump(mode='json'),spec=spec.model_dump(mode='json'),settings=asdict(settings),variant=variant,extras={k:v.model_dump(mode='json') for k,v in (extras or {}).items()},cost_bps=cost_bps,bank=bank.digest,reference=asdict(reference)))
    def record(gen):
        row=history_row(attempts,reports,reference,gen,ev.calls);history.append(row)
        if checkpoint:
            state=dict(identity=identity,generation=gen,rng_state=rng.getstate(),attempts=[dict(genes=c.genes,key=c.key) for c in attempts],population=[dict(genes=c.genes,key=c.key) for c in pop],reports=reports,history=history,elapsed_seconds=resume_elapsed+perf_counter()-start)
            checkpoint(state)
        if progress:progress(row)
    if resume_state is None:
        initial=d.hybrid_seeds(rng,min(3,settings.population_size)) if settings.method=='hybrid' else []
        initial+= [random_genes(rng,d.limits) for _ in range(settings.population_size-len(initial))]
        control=list(random_genes(Random(settings.seed+1),d.limits))
        for k in ('credit_fraction','rental_toggle'):control[d.names.index(k)]=0
        initial[-1]=tuple(control)
        if q.preferences.risk_tolerance=='conservative':
            for slot, cash, debt in [(-1,20,0),(-2,10,20)]:
                g=[0]*len(d.names)
                for name,val in [('annual_cash',cash),('annual_debt',debt),('opening_cash',20)]:g[d.names.index(name)]=min(d.grid,val)
                safe='INV01' if 'INV01' in d.safe else d.safe[0]
                for a in ACCOUNTS:g[d.names.index(f'{a}_{safe}')]=d.grid
                initial[slot]=d.canonical_genes(tuple(g))
        pop=[propose(g) for g in initial];record(0);next_gen=1
    else:
        state=resume_state
        if state['identity']!=identity or not 0<=state['generation']<=settings.generations:raise ValueError('checkpoint search identity mismatch')
        def tuples(v):return tuple(tuples(x) for x in v) if isinstance(v,(tuple,list)) else v
        rng.setstate(tuples(state['rng_state']));resume_elapsed=float(state['elapsed_seconds'])
        if len(state['attempts'])!=settings.population_size*(state['generation']+1) or len(state['population'])!=settings.population_size:raise ValueError('checkpoint attempt/population count mismatch')
        cached=state['reports']
        if set(cached)!={a['key'] for a in state['attempts']}:raise ValueError('checkpoint candidate cache mismatch')
        decimal_fields={'wealth','taxes','credit_draw','max_financial_equity_weight','max_single_equity_weight','unmet_expenses','debt_shortfall','reserve_shortfall','max_property_share','max_combined_ltv','rrif_shortfall','transaction_costs_nominal','terminal_transaction_costs_nominal'}
        for k,v in cached.items():
            rows=[OutcomeC1(**{name:D(str(x)) if name in decimal_fields and x is not None else x for name,x in row.items()}) for row in v['outcomes']]
            if len(rows)!=settings.search_paths:raise ValueError('checkpoint path count mismatch')
            ev.cache[k]=rows;ev.calls+=len(rows)
        def restore(a):
            genes=tuple(a['genes']);c=d.decode(genes)
            if c.key!=a['key']:raise ValueError('checkpoint decoder mismatch')
            if c.key not in policies:
                policies[c.key]=c;reports[c.key]=ev.run(c,settings.search_paths)
                if _canonical(reports[c.key])!=_canonical(cached[c.key]):raise ValueError('checkpoint report mismatch')
            return Candidate(genes,c.key,c,score(reports[c.key]))
        attempts=[restore(a) for a in state['attempts']];pop=[restore(a) for a in state['population']];ev.hits=0
        history=list(state['history']);next_gen=state['generation']+1
        if len(history)!=next_gen:raise ValueError('checkpoint history mismatch')
        if progress:progress(dict(resumed_generation=state['generation'],path_evaluations=ev.calls))
    for gen in range(next_gen,settings.generations+1):
        ranks=ranking(pop)
        def tournament():
            i,j=rng.sample(range(len(pop)),2);return pop[i if ranks[i]<ranks[j] else j if ranks[j]<ranks[i] else rng.choice((i,j))].genes
        kids=[propose(random_genes(rng,d.limits) if settings.method=='random' else d.child(rng,tournament(),tournament(),settings)) for _ in range(settings.population_size)]
        pop=environmental(pop+kids,settings.population_size);record(gen)
    # Refine a frozen shortlist of search-front candidates; include baseline separately.
    first,screen_merges=practical_shortlist(attempts,reports,max(12,settings.finalists*4),reference)
    refined=[];rr={}
    for c in first:
        r=ev.run(policies[c.key],settings.refine_paths);rr[c.key]=r;refined.append(replace(c,score=score(r)))
        if progress:progress(dict(stage="refinement",completed=len(refined),total=len(first)+1,path_evaluations=ev.calls))
    baseline=PolicyCandidate(target,registered,base);br=ev.run(baseline,settings.refine_paths)
    rr[baseline.key]=br
    comparison=refined+[Candidate((),baseline.key,baseline,score(br))]
    chosen,refined_merges=practical_shortlist(comparison,rr,settings.finalists+1,reference)
    chosen=[c for c in chosen if c.key!=baseline.key][:settings.finalists]
    # Selection frozen BEFORE generating independent holdout. No reselection or tuning from holdout.
    selected=[baseline]+[policies[c.key] for c in chosen if c.key!=baseline.key]
    frozen=[c.key for c in selected];f,l=archive(comparison)
    return dict(version='release_c3_search_v1',variant=variant,bank_model=bank_model,cost_bps=cost_bps,universe='expanded_research_only' if extras else 'core',reference=asdict(reference),active_gene_names=d.active_names,screen_merges=screen_merges,refined_merges=refined_merges,tail_screening_effective_count=D(settings.search_paths)*D('.05'),settings=asdict(settings),gene_names=d.names,history=history,search_bank=bank.manifest,search_bank_digest=bank.digest,selected_before_holdout=frozen,selection_digest=_hash(frozen),selected=[dict(key=c.key,policy=c.payload,refined=br if i==0 else rr[c.key]) for i,c in enumerate(selected)],refined_feasible_front=[c.key for c in f],refined_least_violation=[c.key for c in l],search_attempts=[dict(genes=c.genes,key=c.key) for c in attempts],search_candidates=[dict(key=k,policy=policies[k].payload,report=r) for k,r in reports.items()],refined_candidates=[dict(key=c.key,report=rr[c.key]) for c in comparison],search_path_evaluations=ev.calls,cache_hits=len(attempts)-len(reports)+ev.hits,elapsed_seconds=resume_elapsed+perf_counter()-start)
