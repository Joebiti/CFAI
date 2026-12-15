"""Restricted Release B rental and carrying-charge tax adapter. Ordinary tax uses
original kernel. AMT adds 2025 T691 line 7 rental carrying charges exceeding
NOI, plus line 64/79 half of eligible investment interest. No CCA or tax shelter.
"""
from cfai.minimum_tax import *
from cfai.annual_income import annual_income
from dataclasses import replace
def settle_amt_b(tax, taxable, actual, investment, cpp_deduction, history, year, *, foreign=None, employment=Z, net=Z, lift_context=None, dependants=0, extra_addback=Z):
    validate_history(history,year)
    exemption=D(load_parameters('tax',year)['federal']['thresholds'][3])
    # T691 Part 1 lines 15–23, 57–58/79, 84–85, 93–103.
    # Historical loss vintage basis is unavailable; only accept such claims if
    # even the conservative upper bound cannot change AMT or recovery.
    upper=taxable+extra_addback+cpp_deduction+max(Z,actual.realized_capital_gain-investment.taxable_capital_gain)+investment.prior_loss_claim
    if investment.prior_loss_claim and upper>exemption:
        raise NotImplementedError('AMT historical capital-loss basis required above exemption')
    adjusted=max(Z,cents(taxable+extra_addback+max(Z,actual.realized_capital_gain-investment.taxable_capital_gain)+cents(cpp_deduction*D('.5'))-(investment.taxable_eligible_dividends-actual.eligible_dividends)-(investment.taxable_noneligible_dividends-actual.noneligible_dividends)))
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


def rental_amt_addback(noi, interest):
    return max(Z,interest-max(Z,noi))

def annual_income_b(*, rental_gross=Z, rental_current_cost=Z, rental_interest=Z, heloc_interest=Z, rental_disposition_taxable_gain=Z, **kwargs):
    if not any((rental_gross,rental_current_cost,rental_interest,heloc_interest)):
        return annual_income(**kwargs)
    if min(rental_gross,rental_current_cost,rental_interest,heloc_interest,rental_disposition_taxable_gain)<Z:raise ValueError('negative rental/credit amounts')
    if kwargs.get('foreign_withholding_rate') is not None or not kwargs.get('ordinary_amt'):raise NotImplementedError('Release B requires ordinary AMT and no FTC')
    # Gross cash income already includes rent; deductions separate from RRSP/FHSA.
    # Only fully funded interest is claimed by caller; rental current costs accrue.
    ordinary=dict(kwargs);ordinary['other_net_income_deductions']=kwargs.get('other_net_income_deductions',Z)+rental_current_cost+rental_interest+heloc_interest
    ordinary['ordinary_amt']=False;ordinary['amt_history']=()
    base=annual_income(**ordinary)
    if base.net_income_before_floor<Z and rental_current_cost+rental_interest>rental_gross:
        raise NotImplementedError('rental-created noncapital loss carryforward unsupported')
    # T691 line 6 includes net taxable gains from rental property dispositions.
    # Our one-property no-CCA proxy supplies only nonnegative property gains.
    addback=rental_amt_addback(rental_gross-rental_current_cost+rental_disposition_taxable_gain,rental_interest)+cents(heloc_interest*D('.5'))
    from cfai.investments import InvestmentIncome
    tax,amt=settle_amt_b(base.tax,base.taxable_income,kwargs.get('investment_income') or InvestmentIncome(),base.investment,base.payroll.cpp_deduction,kwargs.get('amt_history',()),kwargs.get('year',2026),employment=kwargs['employment_income'],net=base.net_income,lift_context=kwargs.get('lift_context'),dependants=kwargs.get('eligible_reduction_dependants',0),extra_addback=addback)
    return replace(base,tax=tax,amt=amt)
