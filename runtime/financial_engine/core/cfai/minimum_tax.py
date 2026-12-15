"""Restricted ordinary T691/ON428 and single-country nonbusiness FTC model.
2025 forms extrapolated with annual indexed parameters. No special foreign AMT
credit, historic capital-loss AMT basis, shelters, or unmodeled credit types.
"""
from dataclasses import dataclass, replace
from decimal import Decimal as D
from .ledger import cents
from .personal_tax import parameters, ontario_surtax, lift_credit
from .parameters import load_parameters
Z=D('0.00')
AMT_RATE=D('.205'); ON_RATE=D('.2463')

@dataclass(frozen=True)
class AMTVintage:
    year:int
    amount:D
    def __post_init__(self):
        if type(self.year) is not int or self.year<2018 or not isinstance(self.amount,D) or not self.amount.is_finite() or self.amount<=0 or cents(self.amount)!=self.amount:
            raise ValueError('positive cents and valid AMT vintage required')

def validate_history(history,year):
    if not isinstance(history,tuple) or any(not isinstance(v,AMTVintage) for v in history): raise ValueError('AMT history must be a tuple of vintages')
    if any(v.year>=year or v.year<year-7 for v in history) or len({v.year for v in history})!=len(history): raise ValueError('AMT history must contain distinct prior seven years')

@dataclass(frozen=True)
class AMTResult:
    exemption:D
    adjusted_taxable_income:D
    gross_minimum:D
    minimum_credit:D
    minimum_amount:D
    ordinary_federal_tax:D
    additional_federal:D
    additional_ontario:D
    federal_recovery:D
    ontario_basic_recovery:D
    expired:D
    opening:tuple[AMTVintage,...]
    closing:tuple[AMTVintage,...]

@dataclass(frozen=True)
class ForeignTaxResult:
    gross_income:D
    withholding:D
    income_ratio:D
    federal_credit:D
    ontario_credit:D
    uncredited:D


def foreign_credits(tax, taxable, foreign_income, withholding, year, dependants=0):
    """T2209/T2036 ordinary single-country, gross income = net foreign income.
    Elect no 20(12) deduction; no expenses allocable to foreign source, no
    treaty-exempt or business income. ON cap excludes dividend credit, AMT,
    LIFT and health premium; actual credit limited by line 81.
    """
    if not isinstance(withholding,D) or not withholding.is_finite() or cents(withholding)!=withholding or not Z<=withholding<=cents(foreign_income*D('.15')): raise ValueError('ordinary eligible foreign withholding must be cents and at most 15% of gross foreign income')
    ratio=min(D(1),foreign_income/taxable) if taxable>0 else Z
    f=min(withholding,tax.federal_tax,cents(ratio*(tax.federal_tax+tax.federal_dividend_credit_applied)))
    pre=tax.ontario_basic_tax+tax.surtax
    limit=D(parameters(year)['ontario']['reduction_basic'])+D(parameters(year)['ontario']['reduction_dependent'])*dependants
    on_otherwise=pre-min(pre,max(Z,2*limit-pre))
    on_actual=max(Z,pre-tax.ontario_dividend_credit_applied-tax.reduction)
    o=min(withholding-f,on_actual,cents(ratio*on_otherwise))
    return ForeignTaxResult(foreign_income,withholding,ratio,f,o,withholding-f-o)


def settle_amt(tax, taxable, actual, investment, cpp_deduction, history, year, *, foreign=None, employment=Z, net=Z, lift_context=None, dependants=0):
    validate_history(history,year)
    exemption=D(load_parameters('tax',year)['federal']['thresholds'][3])
    # T691 Part 1 lines 15–23, 57–58/79, 84–85, 93–103.
    # Historical loss vintage basis is unavailable; only accept such claims if
    # even the conservative upper bound cannot change AMT or recovery.
    upper=taxable+cpp_deduction+max(Z,actual.realized_capital_gain-investment.taxable_capital_gain)+investment.prior_loss_claim
    if investment.prior_loss_claim and upper>exemption:
        raise NotImplementedError('AMT historical capital-loss basis required above exemption')
    adjusted=max(Z,cents(taxable+max(Z,actual.realized_capital_gain-investment.taxable_capital_gain)+cents(cpp_deduction*D('.5'))-(investment.taxable_eligible_dividends-actual.eligible_dividends)-(investment.taxable_noneligible_dividends-actual.noneligible_dividends)))
    gross=cents(max(Z,adjusted-exemption)*AMT_RATE)
    credit=cents(tax.federal_credit*D('.5'))
    minimum=max(Z,gross-credit)
    ordinary=tax.federal_tax
    if foreign and foreign.withholding and (history or minimum>ordinary-foreign.federal_credit):
        raise NotImplementedError('special foreign tax credit/AMT recovery interaction not implemented')
    added=max(Z,minimum-ordinary)
    recovery=min(max(Z,ordinary-minimum),sum((v.amount for v in history),Z)) if not added else Z
    left=recovery; closing=[]; expired=Z
    for v in sorted(history,key=lambda v:v.year):
        used=min(left,v.amount); left-=used; remaining=v.amount-used
        if v.year==year-7: expired+=remaining
        elif remaining: closing.append(AMTVintage(v.year,remaining))
    if added: closing.append(AMTVintage(year,added))
    # ON428 lines 56–61, then surtax; Worksheet line 72 adds surtax on AMT.
    on_recovery=min(max(Z,tax.ontario_basic_tax-investment.ontario_dividend_credit),cents(recovery*ON_RATE))
    basic=tax.ontario_basic_tax-on_recovery
    surtax=ontario_surtax(basic,year)
    on_amt_base=cents(added*ON_RATE)
    on_added=on_amt_base+ontario_surtax(basic+on_amt_base,year)-surtax if added else Z
    od=min(investment.ontario_dividend_credit,basic+surtax)
    pre=basic+surtax-od
    limit=D(parameters(year)['ontario']['reduction_basic'])+D(parameters(year)['ontario']['reduction_dependent'])*dependants
    reduction=Z if added else min(pre,max(Z,2*limit-pre))
    lift=Z if added or lift_context is None else min(pre-reduction,lift_credit(employment,net,lift_context,year))
    adjusted_tax=replace(tax,federal_tax=ordinary+added-recovery,ontario_basic_tax=basic,surtax=surtax,ontario_dividend_credit_applied=od,reduction=reduction,lift_credit_applied=lift,ontario_amt_additional=on_added)
    return adjusted_tax,AMTResult(exemption,adjusted,gross,credit,minimum,ordinary,added,on_added,recovery,on_recovery,expired,tuple(sorted(history,key=lambda v:v.year)),tuple(closing))
