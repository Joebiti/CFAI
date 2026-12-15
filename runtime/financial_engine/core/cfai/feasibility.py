"""Explicit research constraints, separate from coverage and objective scores.
No claim that a completed but financially infeasible path is unsupported.
"""
from dataclasses import dataclass
from decimal import Decimal as D
from .projection import Evaluation

@dataclass(frozen=True)
class FeasibilityPolicy:
    require_working_expenses: bool = True
    require_retirement_expenses: bool = True
    require_debt_payments: bool = True
    require_no_arrears: bool = True
    require_cash_reserve: bool = False
    minimum_retirement_years: int = 1

    def __post_init__(self):
        for k in ('require_working_expenses','require_retirement_expenses','require_debt_payments','require_no_arrears','require_cash_reserve'):
            if type(getattr(self,k)) is not bool: raise ValueError('explicit constraint switches required')
        if type(self.minimum_retirement_years) is not int or not 1<=self.minimum_retirement_years<=78: raise ValueError('invalid minimum retirement years')

@dataclass(frozen=True)
class FeasibilityResult:
    status: str
    reasons: tuple[str,...]
    # Raw nominal cent amounts / years, not discounted rounded amounts.
    violations: tuple[tuple[str,D],...]
    objectives: tuple[D,D,D] | None


def assess_feasibility(evaluation: Evaluation, policy: FeasibilityPolicy = FeasibilityPolicy()):
    """Preliminary constraint contract. Caller must select policy before search.
    Coverage failures have no numeric constraint/penalty or objective vector.
    Completed economic failures retain their genuine objective vector.
    The amounts are diagnostics, not normalized pymoo constraint magnitudes.
    """
    if not isinstance(evaluation,Evaluation) or not isinstance(policy,FeasibilityPolicy): raise TypeError('typed evaluation and policy required')
    if evaluation.status!='completed':
        return FeasibilityResult('coverage_failure',(evaluation.status,evaluation.code or 'unknown'),(),None)
    r=evaluation.result
    if r is None or r.objectives is None: raise ArithmeticError('completed evaluation missing result')
    if not r.objective_ready:
        return FeasibilityResult('objective_not_ready',r.objectives.objective_reasons,(),None)
    rows=r.rows; z=D(0)
    checks=(('working_expenses',policy.require_working_expenses,sum((x.annual.unmet_expenses for x in rows if x.working),z)),
            ('retirement_expenses',policy.require_retirement_expenses,sum((x.annual.unmet_expenses for x in rows if not x.working),z)),
            ('debt_payments',policy.require_debt_payments,sum((x.annual.debt_payment_shortfall for x in rows),z)),
            ('arrears',policy.require_no_arrears,max((x.annual.closing.tax_arrears+x.annual.closing.payroll_arrears+x.annual.closing.business_arrears for x in rows),default=z)),
            ('cash_reserve',policy.require_cash_reserve,max((x.annual.reserve_shortfall for x in rows),default=z)),
            ('retirement_years',True,D(max(0,policy.minimum_retirement_years-r.objectives.retirement_years))))
    violations=tuple((name,amount) for name,active,amount in checks if active)
    reasons=tuple(name for name,amount in violations if amount>0)
    return FeasibilityResult('financially_infeasible' if reasons else 'feasible',reasons,violations,r.objectives.minimization_vector)
