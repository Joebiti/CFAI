"""Restricted, pure annual registered-account transition. No tax or borrowing.
See docs/registered_accounts.md for coverage and timing conventions.
"""
from dataclasses import dataclass, fields
from decimal import Decimal as D
from importlib.resources import files
import json
from .ledger import cents, grow_balance
from .intake import IntakeProfile

Z = D('0.00')
DATA = json.loads(files('cfai').joinpath('data/accounts_2026.json').read_text())
FH = D(DATA['fhsa_annual_limit'])
LIFE = D(DATA['fhsa_standard_lifetime_limit'])


def money(x):
    if not isinstance(x, D) or not x.is_finite() or x < 0 or x != cents(x):
        raise ValueError('nonnegative finite Decimal money to cents required')
    return x


def integer(x, low, high):
    if type(x) is not int or not low <= x <= high:
        raise ValueError('invalid integer or age/year')
    return x


@dataclass(frozen=True)
class Limits:
    year: int
    rrsp: D
    tfsa: D
    rrsp_projected: bool = False
    tfsa_projected: bool = False
    def __post_init__(self):
        integer(self.year, 2026, 2200)
        for name in ('rrsp', 'tfsa'):
            value = money(getattr(self, name))
            known = DATA[name+'_annual_limit'].get(str(self.year))
            flag = getattr(self, name+'_projected')
            if type(flag) is not bool:
                raise ValueError('projection flag required')
            if known is not None and (value != D(known) or flag):
                raise ValueError('published limits cannot be overridden')
            if known is None and (not flag or value <= 0):
                raise ValueError('explicit positive projected limit required')


def limits_for(year, *, projected_rrsp=None, projected_tfsa=None):
    result = {}
    for name, forecast in [('rrsp', projected_rrsp), ('tfsa', projected_tfsa)]:
        known = DATA[name+'_annual_limit'].get(str(year))
        if known is not None:
            if forecast is not None:
                raise ValueError('do not supply a forecast for a published limit')
            result[name] = D(known)
            result[name+'_projected'] = False
        elif forecast is None:
            raise ValueError(f'missing projected {name} limit for {year}')
        else:
            result[name] = forecast
            result[name+'_projected'] = True
    return Limits(year, **result)


def rrif_factor(age_at_start):
    integer(age_at_start, 0, 130)
    if age_at_start <= 70:
        return D(1) / D(90-age_at_start)
    return D(DATA['rrif_modern_factors'][str(min(age_at_start, 95))])


@dataclass(frozen=True)
class RegisteredState:
    year: int
    birth_year: int
    rrsp: D = Z
    tfsa: D = Z
    rrif: D = Z
    fhsa: D = Z
    rrsp_deduction_limit: D = Z
    rrsp_unused: D = Z
    tfsa_room: D = Z
    fhsa_room: D = Z  # conservative usable room in supported policy, not CRA room after taxable withdrawals
    fhsa_lifetime: D = Z  # cash contributions plus direct RRSP transfers
    fhsa_unused: D = Z
    rrif_open_year: int | None = None
    spouse_birth_year: int | None = None
    fhsa_open_year: int | None = None
    fhsa_closed: bool = False
    fhsa_contributions_blocked: bool = False
    birthday_jan1: bool = False
    spouse_birthday_jan1: bool = False
    fhsa_rrsp_transferred: D = Z

    @property
    def age_end(self): return self.year-self.birth_year
    @property
    def age_start(self): return self.age_end-1+int(self.birthday_jan1)
    @property
    def rrif_age_start(self):
        return self.age_start if self.spouse_birth_year is None else self.year-self.spouse_birth_year-1+int(self.spouse_birthday_jan1)
    @property
    def rrsp_room(self):
        return self.rrsp_deduction_limit-self.rrsp_unused if self.age_end <= 71 else Z
    @property
    def total(self): return self.rrsp+self.tfsa+self.rrif+self.fhsa
    @property
    def fhsa_deadline(self):
        return None if self.fhsa_open_year is None else min(self.fhsa_open_year+15,self.birth_year+71)
    def __post_init__(self):
        integer(self.year, 2026, 2200); integer(self.birth_year, 1900, 2182)
        integer(self.age_end, 18, 130)
        for name in ('rrsp','tfsa','rrif','fhsa','rrsp_deduction_limit','rrsp_unused','tfsa_room','fhsa_room','fhsa_lifetime','fhsa_unused','fhsa_rrsp_transferred'):
            money(getattr(self, name))
        for name in ('birthday_jan1','spouse_birthday_jan1','fhsa_closed','fhsa_contributions_blocked'):
            if type(getattr(self,name)) is not bool: raise ValueError('boolean flag required')
        if self.rrsp_unused > self.rrsp_deduction_limit:
            raise ValueError('unsupported RRSP excess or negative room')
        if self.age_end > 71 and self.rrsp:
            raise ValueError('RRSP must already have matured')
        if self.rrif_open_year is not None:
            # Reject legacy and qualifying RRIF history; adapter attests modern plan.
            integer(self.rrif_open_year, 1993, self.year)
            if self.rrif_open_year == self.year and self.rrif:
                raise ValueError('opening balance cannot predate RRIF establishment')
        if self.rrif and self.rrif_open_year is None: raise ValueError('missing RRIF establishment year')
        if self.spouse_birth_year is not None:
            integer(self.spouse_birth_year, 1900, self.year-18)
            if self.rrif_open_year is None: raise ValueError('spouse election requires existing RRIF')
            integer(self.rrif_age_start, 0, 130)
        elif self.spouse_birthday_jan1: raise ValueError('spouse age missing')
        if self.fhsa_lifetime > LIFE or self.fhsa_rrsp_transferred > self.fhsa_lifetime or self.fhsa_unused > self.fhsa_lifetime-self.fhsa_rrsp_transferred:
            raise ValueError('unsupported FHSA history or excess')
        if self.fhsa_room > min(2*FH,LIFE-self.fhsa_lifetime): raise ValueError('FHSA room exceeds supported maximum')
        if self.fhsa_open_year is None:
            if self.fhsa or self.fhsa_room or self.fhsa_lifetime or self.fhsa_unused or self.fhsa_closed or self.fhsa_contributions_blocked:
                raise ValueError('FHSA history requires first opening year')
        else:
            integer(self.fhsa_open_year, max(2023,self.birth_year+18), min(self.year,self.birth_year+71))
            if self.fhsa_open_year == self.year and (self.fhsa or self.fhsa_lifetime or self.fhsa_unused or self.fhsa_room != FH):
                raise ValueError('first-year opening FHSA must be unfunded with standard room')
            if self.year > self.fhsa_deadline and not self.fhsa_closed:
                raise ValueError('FHSA closure overdue')
            if self.fhsa_closed and (self.fhsa or self.fhsa_room): raise ValueError('closed FHSA cannot hold assets or usable room')
            if self.fhsa_contributions_blocked and self.fhsa_room: raise ValueError('FHSA policy blocks new contributions')


@dataclass(frozen=True)
class Transactions:
    rrsp_contribution: D = Z
    tfsa_contribution: D = Z
    fhsa_contribution: D = Z
    rrsp_withdrawal: D = Z
    tfsa_withdrawal: D = Z
    rrif_extra_withdrawal: D = Z
    fhsa_taxable_withdrawal: D = Z
    rrsp_deduction: D = Z
    fhsa_deduction: D = Z
    rrsp_to_rrif: D = Z  # elective partial/full transfer, in addition to automatic maturity
    open_fhsa: bool = False
    rrsp_to_fhsa: D = Z
    def __post_init__(self):
        for f in fields(self):
            if f.name == 'open_fhsa':
                if type(self.open_fhsa) is not bool: raise ValueError('open_fhsa must be boolean')
            else: money(getattr(self,f.name))


@dataclass(frozen=True)
class RegisteredResult:
    next_state: RegisteredState
    mandatory_rrif: D
    taxable_withdrawals: D
    tax_free_withdrawals: D
    contributions: D
    deductions: D
    rrsp_to_rrif: D
    fhsa_to_rrsp: D
    fhsa_to_rrif: D
    investment_growth: D
    cash_delta: D
    next_limits: Limits
    @property
    def total_withdrawals(self): return self.taxable_withdrawals+self.tax_free_withdrawals


def step(s: RegisteredState, tx: Transactions, *, annual_return: D, available_cash: D,
         earned_income: D, pension_adjustment: D, next_limits: Limits,
         fhsa_open_eligible: bool = False) -> RegisteredResult:
    """Full-year Ontario resident; available_cash is external pre-transaction budget.
    Caller must reconcile income tax/expenses using returned gross cash movements.
    Mandatory RRIF payment at start; other transactions and conversion at year-end.
    """
    money(available_cash); money(pension_adjustment)
    if not isinstance(earned_income,D) or not earned_income.is_finite() or earned_income != cents(earned_income):
        raise ValueError('signed finite RRSP earned income required')
    if not isinstance(annual_return,D) or not annual_return.is_finite() or annual_return < -1:
        raise ValueError('annual return must be finite Decimal >= -1')
    if not isinstance(next_limits,Limits) or next_limits.year != s.year+1: raise ValueError('next-year limits required')
    if type(fhsa_open_eligible) is not bool: raise ValueError('explicit opening eligibility flag required')
    mandatory = Z if s.rrif_open_year is None or s.rrif_open_year == s.year else cents(s.rrif*rrif_factor(s.rrif_age_start))
    rrsp,tfsa,rrif,fhsa = [grow_balance(v,annual_return) for v in (s.rrsp,s.tfsa,s.rrif-mandatory,s.fhsa)]
    growth = rrsp+tfsa+rrif+fhsa+mandatory-s.total
    open_year=s.fhsa_open_year; closed=s.fhsa_closed; blocked=s.fhsa_contributions_blocked; room=s.fhsa_room
    lifetime=s.fhsa_lifetime; unused=s.fhsa_unused
    if tx.open_fhsa:
        if open_year is not None or not fhsa_open_eligible or not 18 <= s.age_end <= 71:
            raise ValueError('FHSA opening not eligible or history already exists')
        open_year=s.year; room=FH
    if tx.rrsp_contribution > s.rrsp_room or tx.tfsa_contribution > s.tfsa_room:
        raise ValueError('contribution exceeds available room')
    participation=tx.fhsa_contribution+tx.rrsp_to_fhsa
    if participation and (open_year is None or closed or blocked or participation > room or lifetime+participation > LIFE):
        raise ValueError('FHSA contribution not supported or exceeds room')
    if participation and tx.fhsa_taxable_withdrawal:
        raise ValueError('same-year FHSA contribution and taxable withdrawal excluded')
    # Withdrawals cannot spend new contributions. No same-year manufactured liquidity.
    for w,b in ((tx.rrsp_withdrawal,rrsp),(tx.tfsa_withdrawal,tfsa),(tx.rrif_extra_withdrawal,rrif),(tx.fhsa_taxable_withdrawal,fhsa)):
        if w>b: raise ValueError('withdrawal exceeds available balance')
    rrsp-=tx.rrsp_withdrawal; tfsa-=tx.tfsa_withdrawal; rrif-=tx.rrif_extra_withdrawal; fhsa-=tx.fhsa_taxable_withdrawal
    if tx.rrsp_to_fhsa:
        if tx.rrsp_to_fhsa>rrsp or s.rrsp_unused or s.age_end>71: raise ValueError("unsupported RRSP to FHSA transfer")
        rrsp-=tx.rrsp_to_fhsa; fhsa+=tx.rrsp_to_fhsa
    taxable=mandatory+tx.rrsp_withdrawal+tx.rrif_extra_withdrawal+tx.fhsa_taxable_withdrawal
    free=tx.tfsa_withdrawal
    contributions=tx.rrsp_contribution+tx.tfsa_contribution+tx.fhsa_contribution
    cash_delta=taxable+free-contributions
    if available_cash+cash_delta<0: raise ValueError('contributions not funded; no implicit borrowing')
    rrsp+=tx.rrsp_contribution; tfsa+=tx.tfsa_contribution; fhsa+=tx.fhsa_contribution
    rrsp_unused=s.rrsp_unused+tx.rrsp_contribution
    unused+=tx.fhsa_contribution; lifetime+=participation; room-=participation
    if tx.rrsp_deduction>min(rrsp_unused,s.rrsp_deduction_limit) or tx.fhsa_deduction>unused:
        raise ValueError('deduction exceeds eligible undeducted contributions')
    rrsp_unused-=tx.rrsp_deduction; unused-=tx.fhsa_deduction
    if tx.fhsa_taxable_withdrawal:
        blocked=True; room=Z  # conservative policy excludes FHSA re-participation
    # Maturity/closure transfers never create income, cash, deduction or consume room.
    to_rrsp=to_rrif=Z
    deadline=None if open_year is None else min(open_year+15,s.birth_year+71)
    if not closed and deadline is not None and s.year>=deadline:
        if s.age_end>=71: to_rrif=fhsa; rrif+=fhsa
        else: to_rrsp=fhsa; rrsp+=fhsa
        fhsa=Z; room=Z; closed=True
    if tx.rrsp_to_rrif>rrsp: raise ValueError('RRSP transfer exceeds balance')
    conversion=rrsp if s.age_end==71 else tx.rrsp_to_rrif
    rrsp-=conversion; rrif+=conversion
    rrif_year=s.rrif_open_year
    if rrif_year is None and (conversion or to_rrif): rrif_year=s.year
    new_room=max(Z,min(cents(max(Z,earned_income)*D(DATA['rrsp_earned_income_rate'])),next_limits.rrsp)-pension_adjustment)
    # unused deduction limit is not the same as contribution room; existing unused contributions persist.
    next_deduction_limit=s.rrsp_deduction_limit-tx.rrsp_deduction+new_room
    next_fhsa_room=Z if open_year is None or closed or blocked else min(LIFE-lifetime,FH+min(FH,room))
    next_s=RegisteredState(year=s.year+1,birth_year=s.birth_year,rrsp=rrsp,tfsa=tfsa,rrif=rrif,fhsa=fhsa,
        rrsp_deduction_limit=next_deduction_limit,rrsp_unused=rrsp_unused,
        tfsa_room=s.tfsa_room-tx.tfsa_contribution+tx.tfsa_withdrawal+next_limits.tfsa,
        fhsa_room=next_fhsa_room,fhsa_lifetime=lifetime,fhsa_unused=unused,rrif_open_year=rrif_year,
        spouse_birth_year=s.spouse_birth_year,fhsa_open_year=open_year,fhsa_closed=closed,
        fhsa_contributions_blocked=blocked,birthday_jan1=s.birthday_jan1,spouse_birthday_jan1=s.spouse_birthday_jan1,fhsa_rrsp_transferred=s.fhsa_rrsp_transferred+tx.rrsp_to_fhsa)
    assert next_s.total == s.total+growth+contributions-taxable-free
    return RegisteredResult(next_s,mandatory,taxable,free,contributions,tx.rrsp_deduction+tx.fhsa_deduction,
        conversion,to_rrsp,to_rrif,growth,cash_delta,next_limits)


def from_profile(p: IntakeProfile, *, supported_history_confirmed: bool,
                 birthday_jan1: bool, spouse_birthday_jan1: bool = False,
                 fhsa_unused: D | None = None, fhsa_closed: bool | None = None) -> RegisteredState:
    """Adapter requiring explicit attestation of supported clean history.
    Intake rrsp_room is available NEW contribution room, not deduction limit.
    TFSA room already includes prior-year withdrawals; never add them here.
    """
    if supported_history_confirmed is not True: raise ValueError('confirm supported history before importing')
    a=p.accounts
    if birthday_jan1 and p.birth_month != 1:
        raise ValueError('January 1 birthday conflicts with intake birth month')
    if any(v is None for v in (a.rrsp_room,a.tfsa_room,a.unused_rrsp_deductions)):
        raise ValueError('unknown contribution or deduction room')
    if a.rrsp_excess_contributions not in (None,Z): raise ValueError('RRSP excess unsupported')
    transfers=Z; blocked=False
    if a.fhsa_open_year is not None:
        if a.fhsa_history_confirmed is not True:
            raise ValueError('explicit ordinary FHSA history attestation required')
        if fhsa_unused is not None and fhsa_unused!=a.fhsa_unused_deductions or fhsa_closed is not None and fhsa_closed!=a.fhsa_closed:
            raise ValueError('conflicting FHSA history inputs')
        fhsa_unused=a.fhsa_unused_deductions; fhsa_closed=a.fhsa_closed
        if any(v is None for v in (a.fhsa_room,a.fhsa_lifetime_contributions,fhsa_unused,fhsa_closed,a.fhsa_lifetime_rrsp_transfers,a.fhsa_contributions_blocked)):
            raise ValueError('complete FHSA opening history, transfers, room and unused deductions required')
        transfers=a.fhsa_lifetime_rrsp_transfers; blocked=a.fhsa_contributions_blocked
        total=a.fhsa_lifetime_contributions+transfers
        if total>min(LIFE,FH*(p.base_year-a.fhsa_open_year)):
            raise ValueError('FHSA historical participation exceeds years available before base year')
        if a.fhsa and not total: raise ValueError('FHSA assets require historical contributions or transfers')
        if not fhsa_closed and not blocked:
            remaining=LIFE-total
            min_room=min(FH,remaining) if a.fhsa_open_year==p.base_year else min(remaining,max(FH,2*FH-total))
            if not min_room<=a.fhsa_room<=min(2*FH,remaining,FH*(p.base_year-a.fhsa_open_year+1)-total):
                raise ValueError('FHSA room inconsistent with ordinary opening history')
        if a.fhsa_open_year==p.base_year and (p.fhsa_eligible is not True or p.residence):
            raise ValueError('base-year FHSA opening requires explicit eligible nonowner')
        if fhsa_unused>a.fhsa_lifetime_contributions:
            raise ValueError('FHSA unused deduction exceeds cash contributions')
    elif a.fhsa or any(v not in (None,Z) for v in (a.fhsa_room,a.fhsa_lifetime_contributions,fhsa_unused,a.fhsa_unused_deductions,a.fhsa_lifetime_rrsp_transfers)) or fhsa_closed or a.fhsa_closed or a.fhsa_contributions_blocked or a.fhsa_history_confirmed:
        raise ValueError('missing FHSA opening history')
    if 2026-p.birth_year>71 and a.rrsp_room:
        raise ValueError('past age 71: available contribution room must be zero; separate deduction limit needed')
    # For over-71 clients with remaining undeducted contributions, the current schema
    # cannot distinguish unused deduction limit from age-blocked contribution room.
    if 2026-p.birth_year>71 and a.unused_rrsp_deductions:
        raise ValueError('past age 71: explicit deduction limit required; construct state directly')
    return RegisteredState(year=p.base_year,birth_year=p.birth_year,rrsp=a.rrsp,tfsa=a.tfsa,rrif=a.rrif,fhsa=a.fhsa,
        rrsp_deduction_limit=a.rrsp_room+a.unused_rrsp_deductions,rrsp_unused=a.unused_rrsp_deductions,
        tfsa_room=a.tfsa_room,fhsa_room=a.fhsa_room or Z,fhsa_lifetime=(a.fhsa_lifetime_contributions or Z)+transfers,
        fhsa_unused=fhsa_unused or Z,rrif_open_year=a.rrif_open_year,spouse_birth_year=a.rrif_elected_spouse_birth_year,
        fhsa_open_year=a.fhsa_open_year,fhsa_closed=fhsa_closed or False,fhsa_contributions_blocked=blocked,fhsa_rrsp_transferred=transfers,birthday_jan1=birthday_jan1,spouse_birthday_jan1=spouse_birthday_jan1)
