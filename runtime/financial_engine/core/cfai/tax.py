"""Gross bracket tax only; deliberately not a final tax liability calculator."""
from dataclasses import dataclass
from decimal import Decimal as D
from .parameters import load_parameters
from .ledger import cents

@dataclass(frozen=True)
class BracketSchedule:
    thresholds: tuple[D, ...]
    rates: tuple[D, ...]
    def __post_init__(self):
        if not self.thresholds or len(self.thresholds)!=len(self.rates):
            raise ValueError('invalid schedule length')
        if any(not isinstance(x,D) or not x.is_finite() for x in self.thresholds+self.rates):
            raise ValueError('finite Decimal required')
        if self.thresholds[0]!=0 or any(a>=b for a,b in zip(self.thresholds,self.thresholds[1:])) or any(not 0<=r<=1 for r in self.rates):
            raise ValueError('invalid schedule')
    def breakdown(self, income: D):
        if not isinstance(income,D) or not income.is_finite() or income<0:
            raise ValueError('nonnegative finite taxable income required')
        return tuple(max(D(0),min(income,self.thresholds[i+1] if i+1<len(self.rates) else income)-lo)*rate for i,(lo,rate) in enumerate(zip(self.thresholds,self.rates)))
    def gross_tax(self,income: D):
        return cents(sum(self.breakdown(income),D(0)))

@dataclass(frozen=True)
class GrossBracketTax:
    year: int
    federal: D
    ontario: D
    @property
    def combined_gross(self):
        return self.federal+self.ontario

def load_schedules(year: int):
    raw=load_parameters('tax',year)
    result=[]
    for k in ('federal','ontario'):
        thresholds=tuple(map(D,raw[k]['thresholds'])); rates=tuple(map(D,raw[k]['rates']))
        # Only provider-generated Ontario cap scenarios can contain empty intervals.
        # Keep the last rate at a repeated boundary (zero-width earlier intervals).
        if k=='ontario' and year>2027 and len(set(thresholds))!=len(thresholds):
            pairs=[(lo,rate) for i,(lo,rate) in enumerate(zip(thresholds,rates)) if i==len(thresholds)-1 or lo!=thresholds[i+1]]
            thresholds,rates=map(tuple,zip(*pairs))
        result.append(BracketSchedule(thresholds,rates))
    return tuple(result)

def gross_bracket_tax(taxable_income: D, year: int=2026):
    federal,ontario=load_schedules(year)
    return GrossBracketTax(year,federal.gross_tax(taxable_income),ontario.gross_tax(taxable_income))
