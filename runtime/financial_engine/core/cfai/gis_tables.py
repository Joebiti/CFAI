"""Source-backed 2026 GIS schedule; future scaling is a scenario, never statutory."""
from bisect import bisect_right
from dataclasses import dataclass
from collections import defaultdict
import csv, hashlib, json
from decimal import Decimal as D
from functools import lru_cache
from pathlib import Path
from .ledger import cents
from .personal_tax import check
from .retirement import month_id, parameters
from .parameters import baseline as baseline_parameters
DATA=Path(__file__).with_name('data')
Z=D(0)

@lru_cache(maxsize=1)
def _tables():
    manifest=json.loads((DATA/'gis_2026_manifest.json').read_text())
    file=DATA/'gis_2026.csv'
    if hashlib.sha256(file.read_bytes()).hexdigest()!=manifest['csv_sha256']:
        raise ValueError('GIS table digest mismatch')
    groups=defaultdict(list)
    with file.open(newline='') as f:
        for r in csv.DictReader(f):
            groups[(int(r['quarter']),r['category'])].append(tuple(D(r[k]) for k in ('lower','upper_exclusive','monthly_gis')))
    if sum(map(len,groups.values()))!=manifest['row_count'] or len(groups)!=16:
        raise ValueError('incomplete official GIS tables')
    baseline=baseline_parameters('retirement')
    result={}
    for (q,cat),rows in groups.items():
        maximum,cutoff,_=map(D,baseline['gis'][cat][q-1]); cursor=Z; previous=maximum
        if rows[0][2]!=maximum: raise ValueError('GIS maximum mismatch')
        for lo,hi,amount in rows:
            if lo!=cursor or hi<=lo or not Z<=amount<=previous: raise ValueError('invalid GIS bands')
            cursor=hi; previous=amount
        if cursor!=cutoff: raise ValueError('GIS cutoff mismatch')
        result[q,cat]=(tuple(r[0] for r in rows),tuple(rows),cutoff)
    return result


def monthly_gis_2026(quarter,category,income):
    """Full-OAS ordinary case; input is already GIS-assessed individual/couple income.
    Table 4 expressly directs above-cutoff recipients to Table 3.
    """
    check(income)
    if type(quarter) is not int or (quarter,category) not in _tables(): raise ValueError('unknown GIS quarter/category')
    starts,rows,cutoff=_tables()[quarter,category]
    if income>=cutoff:
        if category=='partner_allowance': return monthly_gis_2026(quarter,'partner_no_oas_or_allowance',income)
        return Z
    return rows[bisect_right(starts,income)-1][2]


@dataclass(frozen=True)
class GISPaymentMonth:
    year: int
    month: int
    base_income_year: int
    assessment_income: D
    assessment_rule: str
    payment: D
    table_status: str
    estimate_year: int | None = None


def scheduled_gis_details(*,year,category,full_oas,eligible,start_year,start_month,income_two_years_ago,income_previous_year,future_policy='reject', special_assessments=()):
    """Quarterly 2026 lookup or explicitly indexed Q4-2026 table projection.
    Future scenario scales both income bands and amounts by OAS quarterly index factor.
    Optional explicitly accepted special statements; no partial OAS or household inference.
    """
    if future_policy not in ('reject','indexed_q4'): raise ValueError('unknown GIS future policy')
    if type(full_oas) is not bool or type(eligible) is not bool: raise ValueError('explicit eligibility flags required')
    start=month_id(start_year,start_month)
    if not eligible or start>month_id(year,12): return Z,'ineligible',()
    if not full_oas: raise NotImplementedError('partial OAS requires separate GIS entitlement')
    if year<2026 or (year>2026 and future_policy=='reject'): raise NotImplementedError('no published GIS bands for this year')
    from .gis_assessment import SpecialGISAssessment
    if type(special_assessments) is not tuple or any(not isinstance(a,SpecialGISAssessment) for a in special_assessments):
        raise ValueError('immutable special assessment statements required')
    if len({a.period_start_year for a in special_assessments})!=len(special_assessments):
        raise ValueError('multiple special statements in one payment period unsupported')
    if special_assessments and category!='single': raise NotImplementedError('household special assessments pending')
    total=Z; used_special=False; details=[]
    for m in range(1,13):
        if month_id(year,m)<start: continue
        q=(m-1)//3+1
        special=next((a for a in special_assessments if a.applies(year,m)),None)
        income=(special.assessed_income if special else income_two_years_ago if q<=2 else income_previous_year)
        used_special |= special is not None
        check(income)
        if year==2026: amount=monthly_gis_2026(q,category,income)
        else:
            scale=D(parameters(year)['oas_65'][q-1])/D('762.50')
            amount=cents(monthly_gis_2026(4,category,income/scale)*scale)
        total+=amount
        details.append(GISPaymentMonth(year,m,year-2 if q<=2 else year-1,income,special.subsection if special else 'ordinary',amount,'published_2026' if year==2026 else 'projected_q4_indexed',special.estimate_year if special else None))
    if used_special:
        return total,('special_assessment_2026' if year==2026 else 'special_assessment_projected'),tuple(details)
    return total,('verified_table' if year==2026 else 'approximate_not_statutory'),tuple(details)



def scheduled_gis(*,year,category,full_oas,eligible,start_year,start_month,income_two_years_ago,income_previous_year,future_policy='reject',special_assessments=()):
    """Backward-compatible annual amount and provenance interface."""
    amount,method,_=scheduled_gis_details(year=year,category=category,full_oas=full_oas,eligible=eligible,start_year=start_year,start_month=start_month,income_two_years_ago=income_two_years_ago,income_previous_year=income_previous_year,future_policy=future_policy,special_assessments=special_assessments)
    return amount,method


@dataclass(frozen=True)
class PartialGISReference:
    monthly_oas: D
    monthly_base_gis: D
    monthly_topup: D
    monthly_gis: D
    status: str = 'reconstructed_partial_oas_2026'


def _single_components_2026(quarter,income,monthly_oas):
    """Reconstruct ss.12(5),(6),12.1(1) from published single tables.
    For ordinary qualifying factor 1, age 65–74, no OAS deferral.
    The last positive full-OAS band has no top-up; recover base maximum.
    """
    check(income,monthly_oas)
    if type(quarter) is not int or quarter not in range(1,5): raise ValueError('invalid quarter')
    _,rows,_=_tables()[quarter,'single']
    maximum_base=rows[-1][2]+rows[-1][0]//D(24)
    maximum_topup=rows[0][2]-maximum_base
    full=D(baseline_parameters('retirement')['oas_65'][quarter-1])
    if not Z<monthly_oas<=full: raise ValueError('ordinary monthly pension must be positive and no greater than full rate')
    base=max(Z,maximum_base+full-monthly_oas-income//D(24))
    topup=max(Z,maximum_topup-max(Z,income-D(2000))//D(48))
    return base,topup


def partial_gis_reference_2026(*,quarter,income,residence_years,age,ordinary_nondeferred_confirmed):
    """Restricted reference reconstruction, NOT independently verified partial entitlement.
    Full GIS table cutoffs cannot be applied to partial OAS. No household,
    deferral, age-75 increase, sponsorship or special qualifying factor <1.
    """
    if ordinary_nondeferred_confirmed is not True:
        raise ValueError('confirm ordinary resident, factor 1, eligible single nondeferred pension')
    if type(age) is not int or not 65<=age<=74 or type(residence_years) is not int or not 10<=residence_years<40:
        raise NotImplementedError('reference limited to ordinary single age 65–74 with 10–39 qualifying years')
    if type(quarter) is not int or quarter not in range(1,5): raise ValueError('invalid quarter')
    full=D(baseline_parameters('retirement')['oas_65'][quarter-1])
    oas=cents(full*D(residence_years)/40)
    base,topup=_single_components_2026(quarter,income,oas)
    return PartialGISReference(oas,base,topup,base+topup)

@dataclass(frozen=True)
class GISReassessmentReference:
    paid: D
    corrected_entitlement: D
    overpayment: D
    underpayment: D
    affected_months: tuple[int,...]
    status: str = '2026_reference_not_settled'


def reconcile_special_2026(*, paid_months:tuple[GISPaymentMonth,...], original, corrected):
    """Reference delta for a single full-OAS special statement, 2026 months only.
    Caller reconstructs the actual statutory statement components (not raw annual
    net income). No adjudication, payment collection, arrears or cash posting.
    """
    from .gis_assessment import SpecialGISAssessment
    if not isinstance(original,SpecialGISAssessment) or not isinstance(corrected,SpecialGISAssessment): raise ValueError('original and corrected statements required')
    identity=lambda s:(s.period_start_year,s.event_year,s.event_month,s.event,s.subsection)
    if identity(original)!=identity(corrected): raise ValueError('same assessment route and event required')
    if type(paid_months) is not tuple: raise ValueError('immutable monthly audit records required')
    old=Z; new=Z; months=[]; seen=set()
    for m in paid_months:
        if not isinstance(m,GISPaymentMonth) or m.year!=2026 or m.month not in range(1,13) or m.month in seen: raise ValueError('invalid 2026 monthly audit records')
        seen.add(m.month)
        if not original.applies(2026,m.month): continue
        if (m.assessment_rule!=original.subsection or m.assessment_income!=original.assessed_income or m.estimate_year!=original.estimate_year or m.table_status!='published_2026'):
            raise ValueError('audit record does not match original special statement')
        q=(m.month-1)//3+1
        if m.payment!=monthly_gis_2026(q,'single',original.assessed_income): raise ValueError('audit payment differs from published table')
        old+=m.payment;new+=monthly_gis_2026(q,'single',corrected.assessed_income);months.append(m.month)
    if not months: raise ValueError('no affected 2026 payment months')
    return GISReassessmentReference(old,new,max(Z,old-new),max(Z,new-old),tuple(sorted(months)))
