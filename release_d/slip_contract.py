"""Optional historical tax-slip JSON exchange; no tax return computation or automatic mapping.
Strict, bounded, review-only application contract. C.3 financial engine is untouched.
"""
import json,re
from decimal import Decimal as D
from cfai.projection import _hash,_unique,_constant
from cfai2.intake_c1 import FIELDS

MAX_BYTES=262144
TYPES=('T4','T4A','T4A(P)','T4A(OAS)','T4E','T4RSP','T4RIF','T5','T3','T5008','T2202','T4FHSA')
SCHEMA='cfai_tax_slip_v1'

def _money_literal(v):
    if not re.fullmatch(r'-?[0-9]{1,12}(\.[0-9]{1,2})?',v):raise ValueError('Invalid monetary JSON number; use ordinary decimal notation.')
    return D(v)

def stage_slip(data:bytes,*,fictional:bool,prior_digests=()):
    if fictional is not True:raise ValueError('Fictional tax-slip data only.')
    if not isinstance(data,bytes) or not 0<len(data)<=MAX_BYTES:raise ValueError('Slip must be bounded UTF-8 JSON bytes (256 KiB).')
    if not isinstance(prior_digests,(tuple,list)) or len(prior_digests)>100 or any(not isinstance(x,str) or not re.fullmatch('[a-f0-9]{64}',x) for x in prior_digests):raise ValueError('Invalid prior slip digest list.')
    try:obj=json.loads(data.decode('utf-8-sig'),object_pairs_hook=_unique,parse_constant=_constant,parse_float=_money_literal)
    except (ValueError,UnicodeError,RecursionError) as e:raise ValueError('Malformed historical slip JSON.') from e
    if not isinstance(obj,dict):raise ValueError('One JSON object per slip is required.')
    required={'document_type','tax_year','boxes'}
    if not required<=set(obj) or set(obj)-required-{'schema','special_fields'}:raise ValueError('Required fields: document_type, tax_year, boxes; optional schema and empty special_fields only.')
    if obj.get('schema',SCHEMA)!=SCHEMA:raise ValueError('Unsupported slip schema version.')
    if obj.get('special_fields',{})!={}:raise ValueError('Special fields are not supported. Keep only box numbers and amounts; do not include personal identifiers.')
    kind=obj['document_type'];year=obj['tax_year'];boxes=obj['boxes']
    if not isinstance(kind,str) or kind not in TYPES:raise ValueError('Accepted slip types: '+', '.join(TYPES)+'.')
    if type(year)!=int or not 2000<=year<=2026:raise ValueError('Tax year must be an integer from 2000 through 2026 (project snapshot).')
    if not isinstance(boxes,dict) or not 1<=len(boxes)<=200:raise ValueError('Provide 1–200 box entries in an object.')
    clean={};missing=[]
    for k,v in boxes.items():
        if not re.fullmatch(r'[0-9]{2,3}[A-Z]?',k):raise ValueError('Invalid box key: use two or three digits and optional uppercase suffix.')
        if v is None:missing.append(k);continue
        if isinstance(v,bool) or not isinstance(v,(str,int,D)) or not re.fullmatch(r'-?[0-9]{1,12}(\.[0-9]{1,2})?',str(v)):raise ValueError('Use exact CAD amounts (at most 12 integer digits and two decimals), not text, codes or inferred formatting.')
        amount=D(v).quantize(D('.01'));clean[k]=str(abs(amount) if amount==0 else amount)
    if not clean:raise ValueError('At least one populated monetary box is required.')
    fields=FIELDS.get(kind,{})
    # Preserve negative values for review; never propose negative income/premiums
    # under the narrow ordinary nonnegative historical mapping.
    mapped={k:fields[k] for k in clean if k in fields and D(clean[k])>=0}
    canonical={'document_type':kind,'tax_year':year,'boxes':clean,'special_fields':{}}
    digest=_hash(canonical)
    if digest in prior_digests:raise ValueError('identical normalized slip already staged; review possible duplicate')
    return {'schema':SCHEMA,'source_digest':digest,'historical_year':year,'document_type':kind,'boxes':clean,'blank_boxes':sorted(missing),'historical_suggestions':{name:clean[k] for k,name in mapped.items()},'unmapped_boxes':sorted(set(clean)-set(mapped)),'review_required':True,'projection_changes':{},'status':'historical_review_only_not_a_tax_return_or_verified_parser_output'}
