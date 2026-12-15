"""Additive derivative of cfai.registered.step; only growth dispatch differs.
Preserves authoritative transaction, contribution room and maturity rules.
"""
from cfai.registered import (D, Z, FH, LIFE, DATA, money, cents, grow_balance, rrif_factor, RegisteredState, Transactions, Limits, RegisteredResult)

def step(s: RegisteredState, tx: Transactions, *, annual_return: D, available_cash: D,
         earned_income: D, pension_adjustment: D, next_limits: Limits,
         fhsa_open_eligible: bool = False, account_growth=None, mandatory_paid=None) -> RegisteredResult:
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
    if mandatory_paid is not None:
        money(mandatory_paid)
        if mandatory_paid>mandatory:raise ValueError('RRIF paid exceeds required minimum')
        mandatory=mandatory_paid
    rrsp,tfsa,rrif,fhsa = [(grow_balance(v,annual_return) if account_growth is None else account_growth(k,v)) for k,v in zip(('rrsp','tfsa','rrif','fhsa'),(s.rrsp,s.tfsa,s.rrif-mandatory,s.fhsa))]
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

