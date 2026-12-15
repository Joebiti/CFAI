"""Diagnostic ledger for a confirmed correction of 2026 GIS payment months.
Settlement timing is supplied by caller; no inference of adjudication or debt collection.
Only net supplements reported in year of receipt/withholding, not cash repayments.
"""
from dataclasses import dataclass
from decimal import Decimal as D
from .gis_assessment import SpecialGISAssessment
from .gis_tables import reconcile_special_2026
from .registered import money
Z=D(0)
@dataclass(frozen=True)
class GISSettlement:
    year:int
    amount:D # unsigned installment; direction follows reassessment
    def __post_init__(self):
        if type(self.year) is not int or not 2027<=self.year<=2120: raise ValueError('invalid GIS settlement year')
        money(self.amount)
        if not self.amount: raise ValueError('positive installment required')
@dataclass(frozen=True)
class GISCorrection:
    corrected:SpecialGISAssessment
    installments:tuple[GISSettlement,...]
    net_supplements_reporting_confirmed:bool
    def __post_init__(self):
        if not isinstance(self.corrected,SpecialGISAssessment) or self.net_supplements_reporting_confirmed is not True or type(self.installments) is not tuple or any(not isinstance(x,GISSettlement) for x in self.installments): raise ValueError('confirmed corrected statement and net supplement reporting required')
        if tuple(x.year for x in self.installments)!=tuple(sorted(set(x.year for x in self.installments))): raise ValueError('GIS settlement years must be unique and ordered')
    def reconcile(self,original,paid):
        r=reconcile_special_2026(paid_months=paid,original=original,corrected=self.corrected)
        delta=r.underpayment-r.overpayment
        if sum((x.amount for x in self.installments),Z)>abs(delta): raise ValueError('GIS installments exceed reassessed balance')
        return delta
    def settlement(self,year,delta):
        return next((x.amount for x in self.installments if x.year==year),Z)*(1 if delta>=0 else -1)
