"""Independent 2025 form-line arithmetic for ordinary Ontario foreign credits.
Not connected to projections: explicit source/treaty facts and external return
validation required. No AMT, business, multi-country, registered or deduction
allocation inference. Amounts are CAD and already eligible under the form notes.
"""
from dataclasses import dataclass
from decimal import Decimal as D
from cfai.ledger import cents
Z=D(0)
@dataclass(frozen=True)
class OrdinaryForeignInputs:
    net_foreign_nonbusiness:D
    adjusted_net_income:D
    eligible_foreign_tax_paid:D
    basic_federal_tax:D
    federal_line42900:D
    ontario_tax_otherwise_payable:D
    ontario_credit_room:D
    country:str
    eligibility_confirmed:bool
    def __post_init__(self):
        vals=(self.net_foreign_nonbusiness,self.adjusted_net_income,self.eligible_foreign_tax_paid,self.basic_federal_tax,self.federal_line42900,self.ontario_tax_otherwise_payable,self.ontario_credit_room)
        if any(type(v)!=D or not v.is_finite() or v<0 or cents(v)!=v for v in vals):raise ValueError('explicit nonnegative cent amounts required')
        if not self.country.strip() or self.eligibility_confirmed is not True:raise ValueError('explicit ordinary single-country eligibility required')
        if self.eligible_foreign_tax_paid>cents(self.net_foreign_nonbusiness*D('.15')):raise ValueError('outside restricted 15% foreign property-income scope')

def ordinary_credits(x):
    ratio=min(D(1),x.net_foreign_nonbusiness/x.adjusted_net_income) if x.adjusted_net_income else Z
    f_limit=cents(ratio*x.basic_federal_tax);f=min(x.eligible_foreign_tax_paid,f_limit,x.federal_line42900)
    remaining=x.eligible_foreign_tax_paid-f;o_limit=cents(ratio*x.ontario_tax_otherwise_payable);o=min(remaining,o_limit,x.ontario_credit_room,x.ontario_tax_otherwise_payable)
    return dict(t2209_line1=x.eligible_foreign_tax_paid,t2209_line2=f_limit,t2209_line3=f,t2036_line3=remaining,t2036_line4=o_limit,t2036_line5=o,uncredited=remaining-o,ratio=ratio,scope='2025 ordinary restricted form-line arithmetic; no automatic investment tax integration; no 20(11)/20(12), AMT or actual return certification')
