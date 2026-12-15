"""Published 2026 Ontario GAINS table lookup. Eligibility and private income external.
No inferred future payments or automatic household status transitions.
"""
from bisect import bisect_right
from collections import defaultdict
from functools import lru_cache
from decimal import Decimal as D
from pathlib import Path
import csv, hashlib, json
from .ledger import cents
from .personal_tax import check
from .gis_tables import monthly_gis_2026
from .parameters import baseline
Z=D(0); DATA=Path(__file__).with_name('data')

@lru_cache(maxsize=1)
def tables():
    file=DATA/'gains_2026.csv'; manifest=json.loads((DATA/'gains_2026_manifest.json').read_text())
    if hashlib.sha256(file.read_bytes()).hexdigest()!=manifest['csv_sha256']: raise ValueError('GAINS source digest mismatch')
    groups=defaultdict(list)
    with file.open(newline='') as f:
        for r in csv.DictReader(f):
            key=(int(r['quarter']),r['age_group'],r['category'])
            groups[key].append(tuple(D(r[k]) for k in ('lower','upper_exclusive','monthly_gains','monthly_oas','monthly_gis')))
    if len(groups)!=32 or sum(map(len,groups.values()))!=manifest['row_count']: raise ValueError('incomplete GAINS data')
    output={}; p=baseline('retirement')
    for (q,age,category),rows in groups.items():
        last=Z; prior=D(90 if q<3 else 92)
        for lo,hi,g,oas,gis in rows:
            if not (lo==last and hi>lo and Z<=g<=prior): raise ValueError('invalid GAINS income band')
            if oas!=D(p['oas_65' if age=='65-74' else 'oas_75'][q-1]): raise ValueError('OAS mismatch')
            if any(monthly_gis_2026(q,category,x)!=gis for x in (lo,hi-D('.01'))): raise ValueError('GIS endpoint mismatch')
            last=hi; prior=g
        if prior!=Z: raise ValueError('GAINS table ends with nonzero payment')
        output[q,age,category]=(tuple(r[0] for r in rows),tuple(rows),last)
    # immutable values; mapping not exposed via public lookup
    from types import MappingProxyType
    return MappingProxyType(output)

def monthly_gains_2026(*,quarter,age_group,category,private_income,eligible):
    """Assessed private income (not gross taxable income); explicit eligibility required."""
    check(private_income)
    if cents(private_income)!=private_income or type(eligible) is not bool or type(quarter) is not int: raise ValueError('explicit eligibility, integer quarter and cent income required')
    key=(quarter,age_group,category)
    if key not in tables(): raise ValueError('unknown GAINS table')
    if not eligible: return Z
    starts,rows,cutoff=tables()[key]
    if private_income>=cutoff: return Z
    return rows[bisect_right(starts,private_income)-1][2]

def annual_gains_2026(*,category,monthly_assessments):
    """Exactly 12 tuples (age_group, assessed_private_income, eligible), January first.
    No assessment-year or age/eligibility inference. Allows supplied changes midyear.
    """
    if len(monthly_assessments)!=12: raise ValueError('12 monthly assessments required')
    return sum((monthly_gains_2026(quarter=i//3+1,age_group=age,category=category,private_income=income,eligible=eligible) for i,(age,income,eligible) in enumerate(monthly_assessments)),Z)
