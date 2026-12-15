"""Frozen-reference search diagnostics and practical diversity. No holdout tuning."""
from dataclasses import dataclass
from decimal import Decimal as D
from statistics import NormalDist
from cfai.optimizer import hypervolume3, archive
from cfai.projection import _hash
from .search_c import PolicyCandidate, behavior_key
from .registered_gic_b1 import ReadinessPlan
from .release_a import Z,ONE

@dataclass(frozen=True)
class Reference:
    scale:D
    reference:tuple[D,D,D]=(D(1),D(2),D(1))
    def __post_init__(self):
        if not isinstance(self.scale,D) or not self.scale.is_finite() or self.scale<=0 or len(self.reference)!=3 or any(not x.is_finite() for x in self.reference):raise ValueError('invalid fixed reference')
    @classmethod
    def for_case(cls,q):
        # Predeclared case scale; no candidate/holdout-derived extrema.
        return cls(max(D(100000),q.retirement.wealth_target_real))
    def volume(self,points):
        norm=[tuple(D(str(x))/self.scale for x in p) for p in points]
        inside=[p for p in norm if all(x<=r for x,r in zip(p,self.reference))]
        return dict(hypervolume=hypervolume3(inside,self.reference),outside_reference=len(norm)-len(inside),reference=self.reference,scale=self.scale)


def history_row(attempts,reports,ref,gen,calls):
    unique={a.key:a for a in attempts};valid=[a for a in unique.values() if a.score.objectives is not None];feasible=[a for a in valid if a.score.violation==0];f,_=archive(attempts)
    obj=[a.score.objectives for a in f]
    return dict(generation=gen,attempts=len(attempts),unique=len(unique),path_evaluations=calls,feasible_front=len(f),unsupported=len(unique)-len(valid),feasible_unique=len(feasible),unique_fraction=D(len(unique))/len(attempts),feasible_fraction=D(len(feasible))/len(unique),best_objectives=tuple(min(p[k] for p in obj) for k in range(3)) if obj else None,realized_financing_patterns=len({(reports[a.key].get('property_acquisition_rate'),reports[a.key].get('credit_draw_rate')) for a in feasible}),**ref.volume(obj))


def recover_history(result,ref):
    """Retrospective diagnostics for frozen C results, using only search reports."""
    reports={x['key']:x['report'] for x in result['search_candidates']}
    attempts=result['search_attempts'];out=[]
    from .search_c import score
    from cfai.optimizer import Candidate
    for h in result['history']:
        rows=attempts[:h['attempts']]
        c=[Candidate(tuple(a['genes']),a['key'],None,score(_decimal_report(reports[a['key']]))) for a in rows]
        out.append(history_row(c,reports,ref,h['generation'],h['path_evaluations']))
    return out


def _decimal_report(r):
    return {**r,'objective_vector':tuple(D(str(v)) for v in r['objective_vector']) if r['objective_vector'] is not None else None,'minimum_success':D(str(r['minimum_success'])), 'policy_success_rate':D(str(r.get('policy_success_rate',0)))}


def l1(a,b):return sum((abs(a.get(k,Z)-b.get(k,Z)) for k in a.keys()|b.keys()),Z)/2

def policy_distance(a,b):
    """Conservative maximum component distance; financing contracts must match
    exactly for a practical merge. Includes annual and opening weights, schedules,
    GIC policies, and all account targets. Exact discrete differences prevent merge.
    """
    p,q=a.plan,b.plan
    if (p.financing!=q.financing or p.rebalance!=q.rebalance or p.gic_terms!=q.gic_terms or p.registered_gics!=q.registered_gics or p.extra_assets!=q.extra_assets or p.gic_terms_by_year!=q.gic_terms_by_year or p.opening_gics!=q.opening_gics):return ONE
    ds=[l1(a.target,b.target),l1(p.annual.model_dump(),q.annual.model_dump()),l1(p.opening.model_dump(),q.opening.model_dump())]
    ds.extend(l1(a.registered[k],b.registered[k]) for k in a.registered)
    for y in p.by_year.keys()|q.by_year.keys():ds.append(l1(p.by_year.get(y,p.annual).model_dump(),q.by_year.get(y,q.annual).model_dump()))
    for y in p.taxable_targets_by_year.keys()|q.taxable_targets_by_year.keys():ds.append(l1(p.taxable_targets_by_year.get(y,a.target),q.taxable_targets_by_year.get(y,b.target)))
    for y in p.registered_targets_by_year.keys()|q.registered_targets_by_year.keys():
        aa=p.registered_targets_by_year.get(y,a.registered);bb=q.registered_targets_by_year.get(y,b.registered);ds.extend(l1(aa[k],bb[k]) for k in aa)
    return max(ds,default=Z)


def practical_shortlist(items,reports,n,ref):
    f,least=archive(items);pool=f or least
    if not pool:return [],[]
    lo=[min(c.score.objectives[k] for c in pool) for k in range(3)];hi=[max(c.score.objectives[k] for c in pool) for k in range(3)]
    def balance(c):return sum(((x-l)/(h-l))**2 if h>l else Z for x,l,h in zip(c.score.objectives,lo,hi))
    order=[min(pool,key=lambda c:(c.score.objectives[k],c.key)) for k in range(3)]+sorted(pool,key=lambda c:(balance(c),c.key))
    out=[];merged=[];seen=set()
    for c in order:
        if c.key in seen:continue
        seen.add(c.key)
        def similar(old):
            r,s=reports[c.key],reports[old.key]
            if behavior_key(r)==behavior_key(s):return True
            # Proposed, predeclared C.1 exploratory thresholds; no merging
            # distinct financing contracts or different pathwise executions of financing.
            if [(v['property_year'],v.get('credit_draw_year'),v['credit_draw'],v['policy_success']) for v in r['outcomes']]!=[(v['property_year'],v.get('credit_draw_year'),v['credit_draw'],v['policy_success']) for v in s['outcomes']]:return False
            return policy_distance(c.strategy,old.strategy)<=D('.05') and all(abs(x-y)<=ref.scale*D('.005') for x,y in zip(c.score.objectives,old.score.objectives))
        old=next((a for a in out if similar(a)),None)
        if old:merged.append({'key':c.key,'represented_by':old.key});continue
        out.append(c)
        if len(out)>=n:break
    return out,merged


def risk_dimensions(report,first_year=None):
    if report['unsupported_paths']:return {'status':'unavailable_incomplete_coverage'}
    rows=report['outcomes'];n=report['expected_paths'];s=report['confirmed_successes']
    def frac(test):return D(sum(test(x) for x in rows))/n
    return dict(status='descriptive_model_conditional',sample_size=n,tail_effective_count=D(n)*D('.05'),small_sample_downside=n<400,market=first_year or {},downside={'mean_wealth':report['mean_wealth'],'worst5_mean_wealth':report['lower_tail_wealth'],'target_shortfall_probability':report['target_shortfall_probability'],'negative_terminal_wealth_probability':frac(lambda x:x['wealth']<0)},liquidity={'reserve_breach_rate':frac(lambda x:x['reserve_shortfall']>0),'unmet_expense_rate':frac(lambda x:x['unmet_expenses']>0),'rrif_shortfall_rate':frac(lambda x:x['rrif_shortfall']>0)},financing={'debt_shortfall_rate':frac(lambda x:x['debt_shortfall']>0),'credit_draw_rate':report['credit_draw_rate'],'maximum_observed_combined_ltv':max(x['max_combined_ltv'] for x in rows)},concentration={'maximum_observed_financial_equity':max(x['max_financial_equity_weight'] for x in rows),'maximum_observed_single_equity':max(x['max_single_equity_weight'] for x in rows),'maximum_observed_property_share':max(x['max_property_share'] for x in rows)},policy={'observed_success':D(s)/n,'minimum_success':report['minimum_success'],'wilson_lower_95':report['success_wilson_lower_95']},classification='threshold_not_established' if not report['confidence_threshold_met'] else 'pointwise_threshold_met_not_suitability',scope='No arbitrary aggregate risk score; property concentration reported, no new hard threshold.')


def independent_comparison(base,item):
    """Paired descriptive normal intervals for means only; not superiority certification."""
    from statistics import stdev
    from math import sqrt
    if base['bank_digest']!=item['bank_digest']:raise ValueError('unpaired bank')
    a,b=base['outcomes'],item['outcomes'];n=len(a)
    if [x['id'] for x in a]!=[x['id'] for x in b] or not n:raise ValueError('unpaired paths')
    if any(x['status']!='valid' for x in a+b):return {'status':'incomplete_coverage'}
    out={}
    for k in ('wealth','taxes'):
        v=[D(str(y[k]))-D(str(x[k])) for x,y in zip(a,b)];mean=sum(v,Z)/n;se=stdev(v)/D(str(sqrt(n))) if n>1 else None
        out[k]=dict(mean_delta=mean,se=se,pointwise_normal_95=(mean-D('1.96')*se,mean+D('1.96')*se) if se is not None else None)
    out['status']='exploratory_pointwise_not_superiority';out['financial_success_difference']=item['financial_success_rate']-base['financial_success_rate'];return out
