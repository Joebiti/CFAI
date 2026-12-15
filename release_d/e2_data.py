"""Read-only presentation and export data."""
from decimal import Decimal as D
import csv, io, json
from functools import lru_cache
from .intake import ROOT, resolve, preview
from .storage import unpack

def histogram(report):
    rows=report.get('outcomes',[]);n=report.get('expected_paths')
    if not rows or len(rows)!=n or report.get('unsupported_paths') or any(r['status']!='valid' for r in rows):return None
    values=[D(str(r['wealth'])) for r in rows]
    lo=min(values);hi=max(values);step=(hi-lo)/24 if hi>lo else D(1);counts=[0]*24
    for v in values:counts[min(23,int((v-lo)/step))]+=1
    return {'edges':[str(lo+step*i) for i in range(25)],'counts':counts,'count':n}

def profile_for_report(r):
    try:
        packet=resolve(r['contract']['selection']);return {**preview(packet,check_baseline=False),'wealth_target':packet['request']['retirement']['wealth_target_real']}
    except (ValueError,KeyError,TypeError,ArithmeticError):return None

def annual_csv(p):
    b=io.StringIO(newline=''); w=csv.writer(b);w.writerow(['year','nominal_market_net_worth','accessible_cash','liabilities','incurred_income_tax','RRSP contribution','TFSA contribution','FHSA contribution','Non-registered purchase','GIC purchase','Extra debt repayment','Property deposit','Retained surplus','Reserve shortfall','Required debt shortfall','Unmet expenses','Registered allocation JSON','Non-registered pools JSON','Financing JSON'])
    for y in p.get('example_path') or []:
        c=y['capital'];w.writerow([y['year'],y['market_net_worth_nominal'],y['cash_excluding_property'],y['total_liabilities'],y['income_tax'],*[c['registered_contributions'][k] for k in ('rrsp','tfsa','fhsa')],*[c[k] for k in ('liquid_purchase','gic_purchase','extra_debt_paid','property_deposit','retained_unallocated')],*[y[k] for k in ('reserve_shortfall','required_debt_shortfall','unmet_expenses')],json.dumps(y['registered_asset_accounting']),json.dumps(y['taxable']),json.dumps(y['financing'])])
    return b.getvalue().encode('utf-8-sig')

@lru_cache(maxsize=1)
def research():
    return unpack(ROOT / "data/methodology.json")
