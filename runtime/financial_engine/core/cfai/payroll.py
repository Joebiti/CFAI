"""Annual personal CPP/EI obligations for ordinary earnings sources, not pay-period withholding."""
from dataclasses import dataclass
from decimal import Decimal as D
from typing import Literal
from .parameters import load_parameters
from .ledger import cents
from .personal_tax import check

ZERO = D('0.00')
Coverage = Literal['full_year', 'partial_year', 'exempt']


def parameters(year: int = 2026):
    return load_parameters('payroll',year)


def full_year_coverage(*, age_at_year_end: int, receiving_cpp: bool,
                       elected_stop_cpp: bool, has_earnings: bool) -> Coverage:
    """Resolve only unambiguous whole-year cases. Age/election transitions require a later proration module.

    Elected stop must already be effective at Jan 1; election/revocation during year is unsupported.
    Disability and other special exemptions must be explicitly handled by callers.
    """
    if type(age_at_year_end) is not int or not 0 <= age_at_year_end <= 125:
        raise ValueError('invalid age')
    if any(type(x) is not bool for x in (receiving_cpp, elected_stop_cpp, has_earnings)):
        raise ValueError('explicit boolean status required')
    if elected_stop_cpp and not (66 <= age_at_year_end <= 70 and receiving_cpp):
        raise ValueError('stop election requires eligible CPP recipient and full-year effective election')
    if not has_earnings or age_at_year_end < 18 or age_at_year_end > 70:
        return 'exempt'
    if elected_stop_cpp:
        return 'exempt'
    if age_at_year_end in (18, 70):
        raise NotImplementedError('partial-year CPP coverage requires Schedule 8 proration')
    return 'full_year'


@dataclass(frozen=True)
class CPPProjection:
    """Opt-in ordinary projection, assuming employee CPP is correctly assessed.

    Months reflect legal contribution coverage, NOT months worked. For partial
    employment coverage the caller must supply the actual/modelled eligible earnings.
    Self-employment earnings are prorated by Schedule 8 Part 2 months. No death,
    disability, CPP commencement-specific exemption adjustments or T4 reconciliation.
    """
    eligible_months: int = 12
    birth_month: int | None = None
    def __post_init__(self):
        if type(self.eligible_months) is not int or not 0 <= self.eligible_months <= 12:
            raise ValueError('CPP eligible months must be an integer from 0 to 12')
        if self.birth_month is not None and (type(self.birth_month) is not int or not 1 <= self.birth_month <= 12):
            raise ValueError('invalid birth month')
    @property
    def coverage(self) -> Coverage:
        return 'exempt' if self.eligible_months == 0 else 'full_year' if self.eligible_months == 12 else 'partial_year'


def age_eligible_months(age_at_year_end: int, birth_month: int) -> int:
    """Ordinary age rules only; no disability, death or election adjustments."""
    if type(age_at_year_end) is not int or not 0 <= age_at_year_end <= 125 or type(birth_month) is not int or not 1 <= birth_month <= 12:
        raise ValueError('invalid age or birth month')
    if age_at_year_end < 18 or age_at_year_end > 70: return 0
    if age_at_year_end == 18: return 12-birth_month
    if age_at_year_end == 70: return birth_month
    return 12


def validate_projection_age(context: CPPProjection, *, age_at_year_end: int, receiving_cpp: bool, has_earnings: bool) -> None:
    """Validate ordinary age coverage; shortened elective coverage is attested.
    Election validity and effective date are external; no automatic PRB accrual.
    """
    if not isinstance(context, CPPProjection): raise ValueError('invalid CPP projection')
    if not has_earnings: return
    if age_at_year_end in (18,70) and context.birth_month is None:
        raise ValueError('birth month required at age 18 or 70')
    normal=age_eligible_months(age_at_year_end,context.birth_month or 1)
    if context.eligible_months > normal:
        raise ValueError('CPP months exceed age eligibility')
    if context.eligible_months < normal and age_at_year_end == 65:
        if context.birth_month is None or context.eligible_months < context.birth_month-1:
            raise ValueError("shortened age-65 coverage predates election eligibility")
    if context.eligible_months < normal and not (65 <= age_at_year_end <= 70 and receiving_cpp):
        raise NotImplementedError('shortened coverage requires attested CPP recipient election; disability/death unsupported')


@dataclass(frozen=True)
class PayrollResult:
    cpp_base: D
    cpp_first_additional: D
    cpp_second_additional: D
    ei: D
    cpp_credit_base: D
    cpp_deduction: D
    employee_cpp_deduction: D
    self_employed_cpp_deduction: D
    employee_ei: D
    self_employed_ei: D
    employee_cpp_total: D = ZERO
    self_employed_cpp_total: D = ZERO
    cpp_method: str = "legacy_ordinary"
    @property
    def cpp_total(self):
        return self.cpp_base + self.cpp_first_additional + self.cpp_second_additional
    @property
    def total(self):
        return self.cpp_total + self.ei
    @property
    def standard_credit_base(self):
        return self.cpp_credit_base + self.ei


def payroll(*, employment_income: D, business_net_income: D,
            cpp_coverage: Coverage, self_employed_ei_opt_in: bool,
            employment_pensionable_earnings: D | None = None,
            employment_insurable_earnings: D | None = None,
            year: int = 2026, cpp_projection: CPPProjection | None = None) -> PayrollResult:
    """Annual liability estimate. Explicit context permits restricted mixed/partial cases.

    None for pensionable/insurable earnings explicitly assumes all gross employment income qualifies.
    No T4 withholding, overpayment refund or employer-side cost for employees.
    Negative business net income is allowed for a single source. Mixed-source
    projections assume no over/underpayment and no self-employed EI election.
    """
    p = parameters(year)
    check(employment_income)
    if not isinstance(business_net_income, D) or not business_net_income.is_finite():
        raise ValueError('finite Decimal business income required')
    if cpp_coverage not in ('full_year', 'partial_year', 'exempt') or type(self_employed_ei_opt_in) is not bool:
        raise ValueError('explicit supported CPP coverage and EI election required')
    if cpp_projection is None:
        if cpp_coverage == 'partial_year': raise ValueError('partial coverage requires explicit projection context')
        if employment_income and business_net_income:
            raise NotImplementedError('mixed employment/business income requires Schedule 8 reconciliation or explicit ordinary projection')
    else:
        if not isinstance(cpp_projection,CPPProjection) or cpp_projection.coverage != cpp_coverage:
            raise ValueError('CPP projection and coverage disagree')
        if employment_income and business_net_income < 0:
            raise NotImplementedError('mixed business loss requires reconciliation')
        if employment_income and business_net_income and self_employed_ei_opt_in:
            raise NotImplementedError('mixed-source EI election requires Schedule 13 reconciliation')
        if cpp_coverage == 'partial_year' and employment_income and employment_pensionable_earnings is None:
            raise ValueError('partial-year employment requires explicit CPP-eligible earnings')
        if cpp_coverage == 'exempt' and employment_pensionable_earnings not in (None,ZERO):
            raise ValueError('exempt projection cannot have CPP-eligible employment earnings')
    ep = employment_income if employment_pensionable_earnings is None else employment_pensionable_earnings
    ei_earnings = employment_income if employment_insurable_earnings is None else employment_insurable_earnings
    check(ep, ei_earnings)
    if max(ep,ei_earnings)>employment_income:
        raise ValueError('eligible employment earnings exceed gross employment income')
    if cpp_projection is not None:
        return _ordinary_projection(p,employment_income,business_net_income,ep,ei_earnings,self_employed_ei_opt_in,cpp_projection)
    self_employed = not employment_income and business_net_income > 0
    cpp_earnings = max(ZERO,business_net_income) if self_employed else ep
    c = {k:D(v) for k,v in p['cpp'].items()}
    if cpp_coverage == 'exempt':
        cpp_earnings = ZERO
    p1 = max(ZERO,min(cpp_earnings,c['ympe'])-c['basic_exemption'])
    p2 = max(ZERO,min(cpp_earnings,c['yampe'])-c['ympe'])
    factor = D(2) if self_employed else D(1)
    base = cents(factor*c['base_rate']*p1)
    first = cents(factor*c['first_additional_rate']*p1)
    second = cents(factor*c['second_additional_rate']*p2)
    credit = cents(base/2) if self_employed else base
    deduction = base-credit+first+second
    e = {k:D(v) for k,v in p['ei'].items()}
    employee_ei = cents(e['rate']*min(ei_earnings,e['maximum_insurable_earnings']))
    self_ei = cents(e['rate']*min(max(ZERO,business_net_income),e['maximum_insurable_earnings'])) if self_employed_ei_opt_in else ZERO
    return PayrollResult(base,first,second,employee_ei+self_ei,credit,deduction,
                         ZERO if self_employed else deduction,deduction if self_employed else ZERO,
                         employee_ei,self_ei, ZERO if self_employed else base+first+second,
                         base+first+second if self_employed else ZERO)


def _ordinary_projection(p, employment_income, business_net_income, ep, ei_earnings, ei_opt_in, context):
    # Parts 2, 4 and restricted Part 5 of the 2025 Schedule 8. Use exact
    # earnings-band deltas instead of reversing rounded T4 deductions.
    # Employee contribution is modelled as correctly assessed (no overpayment).
    c={k:D(v) for k,v in p['cpp'].items()}; e={k:D(v) for k,v in p['ei'].items()}
    fraction=D(context.eligible_months)/12
    ympe=cents(c['ympe']*fraction); yampe=cents(c['yampe']*fraction)
    exemption=cents(c['basic_exemption']*fraction)
    second_cap=cents((c['yampe']-c['ympe'])*fraction)
    ep=ep if context.eligible_months else ZERO
    business=cents(max(ZERO,business_net_income)*fraction)
    def bands(earnings):
        return (max(ZERO,min(earnings,ympe)-exemption),
                min(second_cap,max(ZERO,min(earnings,yampe)-ympe)))
    e1,e2=bands(ep); t1,t2=bands(ep+business)
    b1,b2=t1-e1,t2-e2
    eb=cents(e1*c['base_rate']); ef=cents(e1*c['first_additional_rate']); es=cents(e2*c['second_additional_rate'])
    sb=cents(2*b1*c['base_rate']); sf=cents(2*b1*c['first_additional_rate']); ss=cents(2*b2*c['second_additional_rate'])
    sc=cents(sb/2); ed=ef+es; sd=sb-sc+sf+ss
    employee_ei=cents(e['rate']*min(ei_earnings,e['maximum_insurable_earnings']))
    self_ei=cents(e['rate']*min(max(ZERO,business_net_income),e['maximum_insurable_earnings'])) if ei_opt_in else ZERO
    return PayrollResult(eb+sb,ef+sf,es+ss,employee_ei+self_ei,eb+sc,ed+sd,ed,sd,employee_ei,self_ei,
                         eb+ef+es,sb+sf+ss,'ordinary_projection_no_t4_reconciliation')
