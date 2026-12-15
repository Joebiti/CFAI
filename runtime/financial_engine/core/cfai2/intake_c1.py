"""Proposed historical slip staging contract. Not an adapter certified against
an actual external notebook export. No projection fields are changed.
"""
import json, re
from decimal import Decimal as D
from cfai.projection import _hash, _unique, _constant
from .preferences import eligibility,BASE_ASSETS

MAX_BYTES=262144
# Deliberately narrow historical suggestion mapping; no tax deduction claims.
FIELDS={'T4':{'14':'historical_employment_income','16':'historical_cpp_contribution','16A':'historical_cpp2_contribution','18':'historical_ei_premium','22':'historical_income_tax_deducted'},'T5':{'13':'historical_canadian_interest'}}

def stage_slip(data:bytes,*,fictional:bool,prior_digests=()):
    if fictional is not True:raise ValueError('fictional data only in unvalidated staging prototype')
    if not isinstance(data,bytes) or len(data)>MAX_BYTES:raise ValueError('slip must be bounded UTF-8 JSON bytes')
    try:obj=json.loads(data.decode('utf-8'),object_pairs_hook=_unique,parse_constant=_constant,parse_float=D)
    except (ValueError,UnicodeError) as e:raise ValueError('malformed historical JSON') from e
    if not isinstance(obj,dict) or set(obj)!={'document_type','tax_year','boxes','special_fields'}:raise ValueError('proposed four-field slip envelope required; actual parser format unverified')
    kind=obj['document_type'];year=obj['tax_year'];boxes=obj['boxes'];special=obj['special_fields']
    if not isinstance(kind,str) or kind not in FIELDS:raise ValueError('unsupported slip type in staging prototype')
    if type(year)!=int or not 2000<=year<=2026:raise ValueError('explicit historical tax year required')
    if not isinstance(boxes,dict) or not isinstance(special,dict):raise ValueError('boxes and special_fields must be objects')
    if special:raise ValueError('nonempty special fields need parser contract validation; not silently ignored')
    clean={}
    for k,v in boxes.items():
        if not re.fullmatch(r'[0-9]{2}[A-Z]?',k):raise ValueError('invalid box key')
        if v is None:continue
        if isinstance(v,bool) or not isinstance(v,(str,int,D)):raise ValueError('numeric box value required')
        if not re.fullmatch(r'[0-9]{1,12}(\.[0-9]{1,2})?',str(v)):raise ValueError('nonnegative exact CAD cents required; no inferred formatting')
        clean[k]=str(D(v).quantize(D('.01')))
    canonical={'document_type':kind,'tax_year':year,'boxes':clean,'special_fields':{}};digest=_hash(canonical)
    if digest in prior_digests:raise ValueError('identical normalized slip already staged; review possible duplicate')
    return {'schema':'cfai2_proposed_slip_stage_v1','source_digest':digest,'historical_year':year,'document_type':kind,'historical_suggestions':{FIELDS[kind][k]:v for k,v in clean.items() if k in FIELDS[kind]},'unmapped_boxes':sorted(set(clean)-set(FIELDS[kind])),'review_required':True,'projection_changes':{},'status':'unvalidated_parser_format_manual_review_only'}

def preflight(q):
    """UI-facing explanatory checks, not a replacement for financial validation."""
    reasons=[];p=q.preferences;e=eligibility(q)
    if not p.confirmed:reasons.append('confirm_investment_preferences')
    if p.investment_style=='active':reasons.append('active_security_selection_unsupported')
    from .release_a import REGISTRY
    if not any(e['opportunities'][k]['status']=='explore' and not REGISTRY[k].equity_like for k in BASE_ASSETS):reasons.append('eligible_liquid_non_equity_fallback_required')
    if q.retirement.years<1:reasons.append('positive_pre_retirement_horizon_required')
    return {'ready_for_core_search':not reasons,'reasons':reasons,'scope':'initial intake screen only; financial evaluation remains mandatory','credit':e['secured_credit'],'property':e['opportunities']['INV12']}
