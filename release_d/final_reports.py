"""CSV export of the supplied final demonstration results."""
import csv, io
FIELDS=['case','policy_index','role','key','paths','unsupported','mean_wealth','tax_pv','lower_tail','financial_success','policy_success','minimum_success','simultaneous_exact_lower_95','gate','property_rate','credit_rate','paired_wealth_delta','paired_tax_delta','wealth_interval_low','wealth_interval_high','objective_labels']

def comparison_csv(result):
    b=io.StringIO(newline='');w=csv.DictWriter(b,fieldnames=FIELDS);w.writeheader()
    for c in result['cases']:
        for i,p in enumerate(c['policies']):
            independent=p.get('independent',{});wealth=independent.get('wealth',{});tax=independent.get('taxes',{});interval=wealth.get('pointwise_normal_95') or (None,None)
            w.writerow({**{k:p.get(k) for k in FIELDS},'case':c['case'],'policy_index':i,'paired_wealth_delta':wealth.get('mean_delta'),'paired_tax_delta':tax.get('mean_delta'),'wealth_interval_low':interval[0],'wealth_interval_high':interval[1],'objective_labels':' / '.join(p.get('objective_labels',[]))})
    return b.getvalue().encode('utf-8-sig')
