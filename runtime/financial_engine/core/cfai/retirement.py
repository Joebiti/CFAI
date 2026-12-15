"""Annual benefit kernel. Monthly dates are entitlement dates, not cash settlement dates."""
from dataclasses import dataclass
from decimal import Decimal as D
from .parameters import load_parameters, baseline
from .ledger import cents
from .personal_tax import check

ZERO = D('0')


def parameters(year=2026):
    return load_parameters('retirement',year)


def month_id(year, month):
    if type(year) is not int or type(month) is not int or not 1 <= month <= 12 or not 1900 <= year <= 2200:
        raise ValueError('invalid calendar date')
    return year*12+month-1


def start_month_at_age(birth_year, birth_month, age):
    """Planning convention: first month after the birthday, no January-1 exception modeled."""
    if type(age) is not int or not 18 <= age <= 95:
        raise ValueError('invalid commencement age')
    n=month_id(birth_year,birth_month)+age*12+1
    y,m=divmod(n,12)
    return y,m+1


def months_paid(year, start_year, start_month):
    s=month_id(start_year,start_month)
    return sum(month_id(year,m)>=s for m in range(1,13))


def cpp_factor(offset_months):
    if type(offset_months) is not int or not -60 <= offset_months <= 60:
        raise ValueError('CPP commencement outside age 60–70 window')
    p=baseline('retirement') # fixed commencement factors under current-policy scenario
    return 1+D(offset_months)*D(p['cpp_early_monthly'] if offset_months<0 else p['cpp_late_monthly'])


def cpp_annual(*, year, start_year, start_month, monthly_at_65=None, offset_months=None, current_monthly=None, index_multiplier=D(1)):
    """Estimate anchored to supplied entitlement. Existing monthly benefit is already age-adjusted."""
    check(index_multiplier)
    if index_multiplier<=0: raise ValueError('positive index multiplier required')
    if current_monthly is not None:
        if monthly_at_65 is not None or offset_months is not None: raise ValueError('choose observed or estimated CPP')
        check(current_monthly); monthly=current_monthly
    else:
        check(monthly_at_65); monthly=monthly_at_65*cpp_factor(offset_months)
    return cents(monthly*index_multiplier)*months_paid(year,start_year,start_month)


def oas_annual(*,year,birth_year,birth_month,start_year,start_month,residence_years_at_start, resident_eligible, quarterly_65=None, quarterly_75=None, qualification_year=None, qualification_month=None, residence_years_at_qualification=None, full_qualification_year=None, full_qualification_month=None):
    """Ordinary resident entitlement, no international agreements or grandfathered rules.
    Explicit schedules required outside 2026. Residence and legal eligibility externally verified.
    """
    if type(resident_eligible) is not bool: raise ValueError('explicit eligibility required')
    b=month_id(birth_year,birth_month); s=month_id(start_year,start_month)
    delay=s-(b+65*12+1)
    if not 0<=delay<=60: raise ValueError('OAS start outside age 65–70 window')
    if type(residence_years_at_start) is not int or not 0<=residence_years_at_start<=min(100,(s-b)//12-18): raise ValueError('invalid qualifying residence')
    if not resident_eligible or residence_years_at_start<10: return ZERO
    if quarterly_65 is None and quarterly_75 is None:
        p=parameters(year); quarterly_65=tuple(map(D,p['oas_65'])); quarterly_75=tuple(map(D,p['oas_75']))
    if quarterly_65 is None or quarterly_75 is None or len(quarterly_65)!=4 or len(quarterly_75)!=4: raise ValueError('four quarterly rates for both age bands required')
    check(*quarterly_65,*quarterly_75)
    # OAS Act s.7.1: compare residency at approval with actuarial increase
    # on residency at initial eligibility, not the product of both increases.
    # Dates represent first eligible payable month, approval assumed preceding month.
    f=D(min(40,residence_years_at_start))/40
    if delay:
        if qualification_year is None or qualification_month is None or residence_years_at_qualification is None:
            raise ValueError('deferred OAS requires initial eligibility date and residency')
        q=month_id(qualification_year,qualification_month)
        if not b+65*12+1<=q<=s: raise ValueError('invalid OAS qualification date')
        rq=residence_years_at_qualification
        if type(rq) is not int or not 10<=rq<=min(residence_years_at_start,(q-b)//12-18):
            raise ValueError('invalid OAS qualification residency')
        f=max(f,D(min(40,rq))/40*(1+D(s-q)*D('.006')))
        if rq<40<=residence_years_at_start:
            if full_qualification_year is None or full_qualification_month is None:
                raise ValueError('full OAS qualification date required after partial qualification')
            fq=month_id(full_qualification_year,full_qualification_month)
            if not q<=fq<=s: raise ValueError('invalid full OAS qualification date')
            f=max(f,1+D(s-fq)*D('.006'))
        elif full_qualification_year is not None or full_qualification_month is not None:
            raise ValueError('unexpected full qualification date')
    elif any(v is not None for v in (qualification_year,qualification_month,residence_years_at_qualification,full_qualification_year,full_qualification_month)):
        raise ValueError('qualification history only required for deferred OAS')
    return sum((cents((quarterly_75 if month_id(year,m)>=b+75*12+1 else quarterly_65)[(m-1)//3]*f) for m in range(1,13) if month_id(year,m)>=s), ZERO)


def employer_pension_annual(*,year,start_year,start_month,annual_at_start,indexation):
    check(annual_at_start,indexation)
    n=months_paid(year,start_year,start_month)
    return cents(annual_at_start*(1+indexation)**max(0,year-start_year)*D(n)/12)


def oas_recovery(net_before_repayment, gross_oas, year=2026):
    check(net_before_repayment,gross_oas)
    p=parameters(year)
    return cents(min(gross_oas,max(ZERO,net_before_repayment-D(p['oas_recovery_threshold']))*D(p['oas_recovery_rate'])))


@dataclass(frozen=True)
class RetirementIncome:
    age_at_year_end: int
    cpp: D=ZERO
    oas: D=ZERO
    gis: D=ZERO
    employer_pension: D=ZERO
    rrif_withdrawals: D=ZERO
    employer_pension_credit_eligible: bool=False
    def __post_init__(self):
        amounts=(self.cpp,self.oas,self.gis,self.employer_pension,self.rrif_withdrawals)
        check(*amounts)
        if any(cents(v)!=v for v in amounts): raise ValueError("retirement payments must be exact cents")
        if type(self.age_at_year_end) is not int or not 18<=self.age_at_year_end<=125: raise ValueError('invalid age')
        if type(self.employer_pension_credit_eligible) is not bool: raise ValueError('explicit pension eligibility required')
        if self.age_at_year_end<60 and self.cpp: raise ValueError('CPP retirement income before 60')
        if self.age_at_year_end<65 and (self.oas or self.gis): raise ValueError('OAS/GIS before 65')
        if self.gis and not self.oas: raise ValueError('GIS requires OAS')
    @property
    def gross(self): return self.cpp+self.oas+self.gis+self.employer_pension+self.rrif_withdrawals
    @property
    def qualifying_pension(self):
        return (self.employer_pension if self.employer_pension_credit_eligible else ZERO)+(self.rrif_withdrawals if self.age_at_year_end>=65 else ZERO)


def retirement_credit_bases(net_income, retirement, year=2026):
    check(net_income); p=parameters(year)
    def age(k):
        return cents(max(ZERO,D(p[k+'_age_max'])-D(p['age_phase_rate'])*max(ZERO,net_income-D(p[k+'_age_threshold'])))) if retirement.age_at_year_end>=65 else ZERO
    return (age('federal')+min(retirement.qualifying_pension,D(p['federal_pension_max'])), age('ontario')+min(retirement.qualifying_pension,D(p['ontario_pension_max'])))


def gis_earnings_exemption(eligible_earnings):
    check(eligible_earnings)
    return cents(min(eligible_earnings,D(5000))+D('.5')*min(D(10000),max(ZERO,eligible_earnings-D(5000))))


def gis_assessable_income(other_adjusted_income, eligible_earnings):
    """Caller supplies other income after GIS-specific statutory adjustments, excluding OAS/GIS.
    Eligible earnings must be net of applicable GIS deductions and not included in other income.
    """
    check(other_adjusted_income,eligible_earnings)
    return cents(other_adjusted_income+eligible_earnings-gis_earnings_exemption(eligible_earnings))


def gis_table_lookup(income, rows, cutoff):
    """Use externally verified contiguous [lower,upper) income bands, not arbitrary extrapolation."""
    check(income,cutoff)
    cursor=ZERO; previous=None; selected=ZERO
    for lo,hi,amount in rows:
        check(lo,hi,amount)
        if lo!=cursor or hi<=lo or (previous is not None and amount>previous): raise ValueError('invalid GIS band table')
        if lo<=income<hi: selected=amount
        cursor=hi; previous=amount
    if cursor!=cutoff: raise ValueError('incomplete GIS table')
    return selected


def gis_annual(*,year,oas_start_year,oas_start_month,full_oas,eligible,category,income_two_years_ago,income_previous_year,quarterly_tables=None,allow_approximation=False):
    """2026 benefit-year calculation. Exact lookup when validated tables supplied.
    Approximation is opt-in and deliberately not represented as statutory entitlement.
    Returns (annual payment, method). Unsupported partial OAS requires actual entitlement.
    """
    p=parameters(year)
    if any(type(x) is not bool for x in (full_oas,eligible,allow_approximation)): raise ValueError('explicit flags required')
    if category not in p['gis']: raise ValueError('unsupported GIS marital category')
    check(income_two_years_ago,income_previous_year)
    start=month_id(oas_start_year,oas_start_month)
    if not eligible or start>month_id(year,12): return ZERO,'ineligible'
    if not full_oas: raise NotImplementedError('partial OAS GIS requires verified actual entitlement')
    if quarterly_tables is None and not allow_approximation: raise NotImplementedError('official GIS band tables required or opt in to approximation')
    if quarterly_tables is not None and len(quarterly_tables)!=4: raise ValueError('four quarterly tables required')
    total=ZERO
    for q,(maximum,cutoff,topup_end) in enumerate(p['gis'][category]):
        maximum,cutoff,topup_end=map(D,(maximum,cutoff,topup_end))
        income=income_two_years_ago if q<2 else income_previous_year
        if category=='partner_allowance' and income>=cutoff:
            raise NotImplementedError('use scheduled_gis for Table 4 to Table 3 transition')
        if quarterly_tables is not None:
            amount=gis_table_lookup(income,quarterly_tables[q],cutoff)
            if amount>maximum: raise ValueError('GIS amount exceeds published maximum')
        else:
            # Approximate ordinary component taper and extra low-income top-up.
            # Calibrate the ordinary component to cutoff and assumed 50% / 25% annual taper.
            taper=D('.5') if category=='single' else D('.25')
            ordinary_at_zero=min(maximum,cutoff*taper/12)
            topup=maximum-ordinary_at_zero
            amount=cents(max(ZERO,ordinary_at_zero*(1-income/cutoff))+topup*max(ZERO,1-income/topup_end))
        count=sum(month_id(year,m)>=start for m in range(q*3+1,q*3+4))
        total+=amount*count
    return total,'caller_supplied_table' if quarterly_tables is not None else 'approximate_not_statutory'
