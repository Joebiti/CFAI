"""Conservative forward-only ordinary rental noncapital-loss ledger.
No opening historical noncapital claims, carrybacks, CCA, ABIL or AMT-vintage
inference. T1 net income unchanged by prior noncapital claims (line 25200).
Claim only where a conservative pre-claim AMT bound is below exemption.
"""
from dataclasses import dataclass,fields,replace
from .tax_b import *
from cfai.annual_income import AnnualIncomeResult
from cfai.investments import InvestmentIncome

@dataclass(frozen=True)
class LossVintage:
    year:int
    amount:D
    def __post_init__(self):
        if type(self.year) is not int or self.year<2026 or self.amount<=Z or cents(self.amount)!=self.amount:raise ValueError('positive post-2025 ordinary loss vintage required')

@dataclass(frozen=True)
class ReadinessIncome(AnnualIncomeResult):
    noncapital_created:D=Z
    noncapital_claim:D=Z
    noncapital_expired:D=Z
    noncapital_deferred:D=Z
    noncapital_closing:tuple[LossVintage,...]=()


def advance_losses(opening,year,claim,created):
    if any(v.year>=year or v.year<year-20 for v in opening) or len({v.year for v in opening})!=len(opening):raise ValueError('invalid noncapital loss chronology')
    if not Z<=claim<=sum((v.amount for v in opening),Z) or created<Z:raise ValueError('invalid loss use')
    remaining=claim;closing=[];expired=Z
    for v in sorted(opening,key=lambda v:v.year):
        used=min(remaining,v.amount);remaining-=used;rest=v.amount-used
        if v.year==year-20:expired+=rest
        elif rest:closing.append(LossVintage(v.year,rest))
    if created:closing.append(LossVintage(year,created))
    if sum((v.amount for v in closing),Z)!=sum((v.amount for v in opening),Z)-claim-expired+created:raise ArithmeticError('loss bridge')
    return tuple(closing),expired


def annual_income_b1(*,noncapital_opening=(),rental_gross=Z,rental_current_cost=Z,rental_interest=Z,heloc_interest=Z,rental_disposition_taxable_gain=Z,**kwargs):
    if min(rental_gross,rental_current_cost,rental_interest,heloc_interest,rental_disposition_taxable_gain)<Z:raise ValueError('negative rental/credit amounts')
    if kwargs.get('foreign_withholding_rate') is not None or not kwargs.get('ordinary_amt'):raise NotImplementedError('B.1 requires ordinary AMT and no FTC')
    # Identical original result in the unchanged no-financing case.
    if not noncapital_opening and not any((rental_gross,rental_current_cost,rental_interest,heloc_interest)):
        return annual_income_b(**kwargs)
    ordinary=dict(kwargs);ordinary['other_net_income_deductions']=kwargs.get('other_net_income_deductions',Z)+rental_current_cost+rental_interest+heloc_interest
    ordinary['ordinary_amt']=False;ordinary['amt_history']=()
    base=annual_income(**ordinary);year=kwargs.get('year',2026)
    # A restricted ordinary rental loss, not a general T1A reconstruction.
    # Count only the negative pre-floor income attributable to this rental,
    # before elective registered deductions can enlarge the loss.
    raw_without_registered=base.net_income_before_floor+kwargs.get('other_net_income_deductions',Z)
    created=min(max(Z,-raw_without_registered),max(Z,rental_current_cost+rental_interest-rental_gross))
    actual=kwargs.get('investment_income') or InvestmentIncome()
    addback=rental_amt_addback(rental_gross-rental_current_cost+rental_disposition_taxable_gain,rental_interest)+cents(heloc_interest*D('.5'))
    # Full addback upper bound avoids relying on unavailable historical AMT basis.
    exemption=D(load_parameters('tax',year)['federal']['thresholds'][3]);upper=base.taxable_income+addback+base.payroll.cpp_deduction+max(Z,actual.realized_capital_gain-base.investment.taxable_capital_gain)+base.investment.prior_loss_claim
    avail=sum((v.amount for v in noncapital_opening),Z);candidate=min(avail,base.taxable_income)
    claim=candidate if upper<=exemption else Z
    if claim:
        base=annual_income(**{**ordinary,'taxable_income_deductions':ordinary.get('taxable_income_deductions',Z)+claim})
    closing,expired=advance_losses(noncapital_opening,year,claim,created)
    tax,amt=settle_amt_b(base.tax,base.taxable_income,actual,base.investment,base.payroll.cpp_deduction,kwargs.get('amt_history',()),year,employment=kwargs['employment_income'],net=base.net_income,lift_context=kwargs.get('lift_context'),dependants=kwargs.get('eligible_reduction_dependants',0),extra_addback=addback)
    final=replace(base,tax=tax,amt=amt)
    return ReadinessIncome(**{f.name:getattr(final,f.name) for f in fields(AnnualIncomeResult)},noncapital_created=created,noncapital_claim=claim,noncapital_expired=expired,noncapital_deferred=candidate-claim,noncapital_closing=closing)
