"""Limited annual ordinary-income tax model; not a complete T1 return."""
from dataclasses import dataclass
from decimal import Decimal as D
from .parameters import load_parameters
from .tax import gross_bracket_tax
from .ledger import cents

ZERO = D(0)

def parameters(year):
    return load_parameters('credits',year)

def check(*values):
    if any(not isinstance(v,D) or not v.is_finite() or v<0 for v in values):
        raise ValueError('nonnegative finite Decimal required')

def federal_bpa(net_income, year=2026):
    check(net_income)
    p=parameters(year)['federal']
    hi,lo,start,end=(D(p[k]) for k in ('bpa_max','bpa_min','phase_start','phase_end'))
    return cents(hi-(hi-lo)*min(D(1),max(ZERO,(net_income-start)/(end-start))))

def health_premium(taxable_income, year=2026):
    check(taxable_income)
    result=ZERO
    for threshold,base,rate,cap in parameters(year)['ontario']['health_premium']:
        if taxable_income>D(threshold):
            result=min(D(cap),D(base)+(taxable_income-D(threshold))*D(rate))
    return cents(result)

def ontario_surtax(basic_tax,year=2026):
    check(basic_tax)
    p=parameters(year)['ontario']
    return cents(sum((max(ZERO,basic_tax-D(t))*D(r) for t,r in zip(p['surtax_thresholds'],p['surtax_rates'])),ZERO))

@dataclass(frozen=True)
class LiftContext:
    """Explicitly attested ordinary LIFT case; no special adjusted-income items.
    partner_adjusted_net_income=0 for an eligible single filer, not unknown.
    Eligibility (residency, incarceration and other conditions) is external.
    """
    eligible: bool
    partner_adjusted_net_income: D
    def __post_init__(self):
        if type(self.eligible) is not bool: raise ValueError('explicit LIFT eligibility required')
        check(self.partner_adjusted_net_income)
        if cents(self.partner_adjusted_net_income)!=self.partner_adjusted_net_income:
            raise ValueError('partner adjusted income must be cents')


def lift_credit(employment_income, adjusted_net_income, context, year=2026):
    check(employment_income,adjusted_net_income)
    if not isinstance(context,LiftContext): raise ValueError('explicit LIFT context required')
    if not context.eligible: return ZERO
    p={k:D(v) for k,v in parameters(year)['ontario']['lift'].items()}
    base=min(p['maximum'],employment_income*p['employment_rate'])
    excess=max(ZERO,adjusted_net_income-p['individual_threshold'],
               adjusted_net_income+context.partner_adjusted_net_income-p['family_threshold'])
    return cents(max(ZERO,base-p['phase_rate']*excess))


@dataclass(frozen=True)
class PersonalTaxResult:
    federal_gross: D
    ontario_gross: D
    federal_bpa: D
    employment_amount: D
    federal_credit: D
    ontario_credit: D
    federal_tax: D
    ontario_basic_tax: D
    surtax: D
    reduction: D
    health_premium: D
    federal_dividend_credit_applied: D = ZERO
    ontario_dividend_credit_applied: D = ZERO
    lift_credit_applied: D = ZERO
    lift_status: str = "not_assessed"
    ontario_amt_additional: D = ZERO
    ontario_foreign_credit: D = ZERO
    @property
    def ontario_tax(self):
        return self.ontario_basic_tax+self.surtax-self.ontario_dividend_credit_applied-self.reduction-self.lift_credit_applied+self.health_premium+self.ontario_amt_additional-self.ontario_foreign_credit
    @property
    def combined(self):
        return self.federal_tax+self.ontario_tax

def personal_tax(*,net_income:D,taxable_income:D,employment_income:D, federal_extra_credit_base:D,ontario_extra_credit_base:D,eligible_reduction_dependants:int,year:int=2026, federal_dividend_credit:D=ZERO, ontario_dividend_credit:D=ZERO, lift_context:LiftContext|None=None):
    """Extra bases must be externally verified eligible amounts at the standard credit rate.
    Dividend credits are dollar amounts computed by the investment tax module.
    No other special-rate credits, AMT, refundable credits or recovery tax.
    Dependant count is an externally determined ON reduction claim count, not household size.
    """
    check(net_income,taxable_income,employment_income,federal_extra_credit_base,ontario_extra_credit_base,federal_dividend_credit,ontario_dividend_credit)
    if taxable_income>net_income: raise ValueError('taxable income exceeds net income')
    if type(eligible_reduction_dependants) is not int or eligible_reduction_dependants<0: raise ValueError('invalid dependant claim count')
    p=parameters(year); f=p['federal']; o=p['ontario']
    gross=gross_bracket_tax(taxable_income,year)
    bpa=federal_bpa(net_income,year); cea=min(employment_income,D(f['employment_max']))
    fc=cents((bpa+cea+federal_extra_credit_base)*D(f['credit_rate']))
    oc=cents((D(o['bpa'])+ontario_extra_credit_base)*D(o['credit_rate']))
    ft=max(ZERO,gross.federal-fc); ob=max(ZERO,gross.ontario-oc)
    st=ontario_surtax(ob,year)
    fd=min(ft,cents(federal_dividend_credit)); ft-=fd
    od=min(ob+st,cents(ontario_dividend_credit)); pre=ob+st-od
    limit=D(o['reduction_basic'])+D(o['reduction_dependent'])*eligible_reduction_dependants
    reduction=min(pre,max(ZERO,2*limit-pre))
    lift = ZERO if lift_context is None else min(pre-reduction,lift_credit(employment_income,net_income,lift_context,year))
    status = 'not_assessed' if lift_context is None else 'assessed_ordinary' if lift_context.eligible else 'ineligible_attested'
    return PersonalTaxResult(gross.federal,gross.ontario,bpa,cea,fc,oc,ft,ob,st,reduction,health_premium(taxable_income,year),fd,od,lift,status)
