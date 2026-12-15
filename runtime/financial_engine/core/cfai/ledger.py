"""Pure accounting primitives; no statutory tax or withdrawal rules."""
from decimal import Decimal, ROUND_HALF_UP
from dataclasses import dataclass
D=Decimal
ZERO=D('0.00')
def cents(x):
    if not isinstance(x,Decimal) or not x.is_finite(): raise ValueError('finite Decimal required')
    return x.quantize(D('.01'), rounding=ROUND_HALF_UP)
@dataclass(frozen=True)
class DebtResult:
    closing: Decimal
    interest: Decimal
    payment: Decimal

def debt_step(balance, rate, payment, available):
    balance,payment,available=map(cents,(balance,payment,available))
    if min(balance,payment,available)<0 or not rate.is_finite() or rate<0: raise ValueError('invalid debt inputs')
    interest=cents(balance*rate)
    paid=min(balance+interest,payment,available)
    return DebtResult(balance+interest-paid,interest,paid)
@dataclass(frozen=True)
class CashResult:
    closing: Decimal
    funded: Decimal
    unmet: Decimal

def settle_cash(opening, inflows, required):
    opening,inflows,required=map(cents,(opening,inflows,required))
    if min(opening,inflows,required)<0: raise ValueError('negative cash input')
    funded=min(opening+inflows,required)
    return CashResult(opening+inflows-funded,funded,required-funded)

def grow_balance(opening, annual_return):
    opening=cents(opening)
    if opening<0 or not annual_return.is_finite() or annual_return < -1: raise ValueError('invalid balance or return')
    return cents(opening*(1+annual_return))
