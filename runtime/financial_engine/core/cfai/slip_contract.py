"""Proposed team handoff schema; not a CRA parser or tax-box mapping.
Raw boxes are retained as decimal strings, never automatically added to income.
"""
from decimal import Decimal as D, localcontext
from typing import Literal, Annotated
import json
from pydantic import BaseModel, ConfigDict, Field, model_validator, field_validator
from .projection import _unique, _constant

Identifier=Annotated[str,Field(pattern=r'^[A-Za-z0-9_-]+$',min_length=1,max_length=80)]
Amount=Annotated[str,Field(pattern=r'^-?(0|[1-9][0-9]*)(\.[0-9]{1,2})?$',max_length=40)]
class Contract(BaseModel):
    model_config=ConfigDict(extra='forbid',frozen=True,strict=True)
class TaxBox(Contract):
    box: Identifier
    amount: Amount | None
class TaxSlip(Contract):
    slip_id: Identifier # stable pseudonymous original/amendment identity
    issuer_ref: Identifier
    slip_type: Identifier
    revision: int=Field(ge=0)
    state: Literal['active','superseded','cancelled']
    extraction_method: Literal['manual','ocr','digital','other']
    review_status: Literal['unreviewed','verified','needs_review']
    boxes: tuple[TaxBox,...]
    @model_validator(mode='after')
    def unique_boxes(self):
        if not self.boxes or len({b.box for b in self.boxes})!=len(self.boxes):raise ValueError('nonempty unique box identifiers required')
        return self
class SlipBatch(Contract):
    schema_version: Literal['1.0']='1.0'
    client_id: Identifier
    tax_year: int=Field(ge=1950,le=2026)
    currency: Literal['CAD']='CAD'
    slips: tuple[TaxSlip,...]
    @model_validator(mode='after')
    def revisions(self):
        groups={}
        for s in self.slips:groups.setdefault(s.slip_id,[]).append(s)
        for group in groups.values():
            ordered=sorted(group,key=lambda s:s.revision)
            if len({s.revision for s in ordered})!=len(ordered):raise ValueError('duplicate slip revision')
            if len({(s.issuer_ref,s.slip_type) for s in ordered})!=1:raise ValueError('revision identity changed')
            if any(s.state!='superseded' for s in ordered[:-1]) or ordered[-1].state not in ('active','cancelled'):raise ValueError('only latest revision may be active or cancelled')
        return self
    @classmethod
    def from_json(cls,payload):
        json.loads(payload,object_pairs_hook=_unique,parse_constant=_constant)
        return cls.model_validate_json(payload,strict=True)

class BoxReference(Contract):
    slip_id: Identifier
    box: Identifier
class ManualComparison(Contract):
    """Caller asserts that boxes have identical semantic units to the intake total.
    No mapping from slip type or taxable to gross cash is inferred here.
    """
    intake_field: Identifier
    intake_amount: Amount | None
    references: tuple[BoxReference,...]
    same_basis_confirmed: Literal[True]
    @field_validator('same_basis_confirmed',mode='before')
    @classmethod
    def true_only(cls,v):
        if v is not True:raise ValueError('explicit true attestation required')
        return v
    @model_validator(mode='after')
    def refs(self):
        if not self.references or len({(r.slip_id,r.box) for r in self.references})!=len(self.references):raise ValueError('nonempty unique references required')
        return self

def compare_manual(batch: SlipBatch,comparison: ManualComparison,*,client_id:str,tax_year:int):
    """Compare explicitly selected same-year amounts; never modify the profile."""
    batch=SlipBatch.from_json(batch.model_dump_json());comparison=ManualComparison.model_validate_json(comparison.model_dump_json(),strict=True)
    if (batch.client_id,batch.tax_year)!=(client_id,tax_year):raise ValueError('client or tax-year mismatch')
    active={s.slip_id:s for s in batch.slips if s.state=='active'}
    # Amount strings are at most 40 characters; allow enough digits for exact sum.
    with localcontext() as ctx:
        ctx.prec=45+len(str(len(comparison.references)))
        return _compare(active,comparison)

def _compare(active,comparison):
    total=D(0)
    for ref in comparison.references:
        slip=active.get(ref.slip_id)
        if slip is None or slip.review_status!='verified':return {'status':'unresolved','slip_total':None,'difference':None}
        box=next((b for b in slip.boxes if b.box==ref.box),None)
        if box is None or box.amount is None:return {'status':'unresolved','slip_total':None,'difference':None}
        total+=D(box.amount)
    if comparison.intake_amount is None:return {'status':'unresolved','slip_total':total,'difference':None}
    diff=total-D(comparison.intake_amount)
    return {'status':'matched' if diff==0 else 'mismatch','slip_total':total,'difference':diff}
