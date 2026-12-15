"""Restricted fictional transaction-calendar policy, NOT real-client tax advice.

Evaluate an entire immutable plan before releasing any recognized loss. The caller
asserts ordinary eligible capital property and complete acquisition/right-to-buy
coverage for the taxpayer and all affiliates/accounts over the declared interval.
Any identical-property acquisition/right within +/-30 days blocks recognition,
regardless of end-of-window ownership. This is a sufficient-condition policy,
not a general superficial-loss detector or a calculation of denied losses.
"""
from dataclasses import dataclass
from datetime import date
from decimal import Decimal as D, localcontext
from typing import Literal
from .investments import Z, money, aggregate_income, InvestmentIncome
from .ledger import cents
from .multi_pool import (SyntheticTaxablePortfolio, PoolAction, PortfolioStep,
                         Instrument, UnsupportedPoolLossSale, _ACCOUNTING_CONTEXT,
                         _step_taxable_portfolio, InsufficientPortfolioCash)
from .annual_income import annual_income, AnnualIncomeResult
from .parameters import ParameterProvider, load_parameters

POLICY = 'synthetic_ordinary_capital_property_complete_acquisition_calendar_v1'
INSTRUMENTS = ('synthetic_equity', 'synthetic_fixed_income')
ACCOUNTS = ('taxpayer_other_taxable', 'taxpayer_registered', 'affiliate_taxable',
            'affiliate_registered', 'affiliate_other')


def _date(x):
    if type(x) is not date:
        raise ValueError('explicit calendar date required (not datetime)')


@dataclass(frozen=True)
class OtherAcquisition:
    """Identical-property acquisition or acquisition right outside the two pools.
    Account and event are labels for audit, not a statutory affiliation test.
    """
    day: date
    instrument: Instrument
    account: str
    event: Literal['acquisition', 'right_to_acquire'] = 'acquisition'
    through: date | None = None  # inclusive interval for a right held over time

    def __post_init__(self):
        _date(self.day)
        if self.instrument not in INSTRUMENTS or self.account not in ACCOUNTS or self.event not in ('acquisition','right_to_acquire'):
            raise ValueError('unknown synthetic property, account or acquisition event')
        if self.through is not None:
            _date(self.through)
            if self.event != 'right_to_acquire' or self.through < self.day:
                raise ValueError('only acquisition rights can span an ordered date interval')


@dataclass(frozen=True)
class DatedPoolAction:
    day: date
    equity: PoolAction = PoolAction()
    fixed_income: PoolAction = PoolAction()
    cash_delta: D = Z  # external cash before step, not taxable investment income

    def __post_init__(self):
        _date(self.day)
        if type(self.equity) is not PoolAction or type(self.fixed_income) is not PoolAction:
            raise ValueError('explicit pool actions required')
        with localcontext(_ACCOUNTING_CONTEXT):
            if cents(self.cash_delta) != self.cash_delta:
                raise ValueError('external cash delta must be exact cents')


@dataclass(frozen=True)
class SyntheticLossPlan:
    """Complete fictional plan; no unlisted identical-property acquisition/right
    in ANY account of the taxpayer or affiliate over the coverage interval.
    Opening holdings' acquisition events inside the interval must be listed as
    other acquisitions if they precede the first modeled step. No actual client
    inference, special loss property, transfers in kind, or unknown rights.
    """
    coverage_start: date
    coverage_end: date
    steps: tuple[DatedPoolAction, ...]
    other_acquisitions: tuple[OtherAcquisition, ...]
    assumption: str  # required deliberate opt-in; not a strategy gene

    def __post_init__(self):
        _date(self.coverage_start); _date(self.coverage_end)
        if self.assumption != POLICY:
            raise ValueError('explicit restricted synthetic calendar assumption required')
        if self.coverage_end < self.coverage_start:
            raise ValueError('invalid calendar coverage interval')
        if type(self.steps) is not tuple or not self.steps or any(type(s) is not DatedPoolAction for s in self.steps):
            raise ValueError('nonempty immutable dated steps required')
        if type(self.other_acquisitions) is not tuple or any(type(a) is not OtherAcquisition for a in self.other_acquisitions):
            raise ValueError('immutable external acquisition events required')
        days = [s.day for s in self.steps]
        if any(a >= b for a,b in zip(days,days[1:])):
            raise ValueError('one combined action per day, strictly increasing dates required')
        if days[0] < self.coverage_start or days[-1] > self.coverage_end or any(not self.coverage_start <= a.day <= (a.through or a.day) <= self.coverage_end for a in self.other_acquisitions):
            raise ValueError('events outside declared complete calendar coverage')


@dataclass(frozen=True)
class LossWindow:
    day: date
    instrument: Instrument
    complete: bool
    conflicts: tuple[tuple[date,date,str,str], ...]

    @property
    def eligible(self):
        return self.complete and not self.conflicts


class UnsupportedExternalTaxableAcquisition(ValueError):
    """Same taxpayer's actual taxable purchase must enter combined ACB."""


class RestrictedLossConflict(UnsupportedPoolLossSale):
    def __init__(self, window: LossWindow, detail: str):
        self.window = window
        reason = 'incomplete +/-30-day calendar' if not window.complete else 'identical-property acquisitions/rights in inclusive window'
        super().__init__(window.instrument, f'{window.day}: {reason}; {detail}; conflicts={window.conflicts}')


@dataclass(frozen=True)
class DatedPortfolioResult:
    action: DatedPoolAction
    portfolio: PortfolioStep
    windows: tuple[LossWindow, LossWindow]


@dataclass(frozen=True)
class RestrictedPlanResult:
    plan: SyntheticLossPlan
    steps: tuple[DatedPortfolioResult, ...]

    @property
    def closing(self):
        return self.steps[-1].portfolio.closing

    @property
    def closing_cash(self):
        return self.steps[-1].portfolio.closing_cash

    @property
    def years(self):
        return tuple(range(self.plan.steps[0].day.year, self.plan.steps[-1].day.year + 1))

    def income_for_year(self, year: int) -> InvestmentIncome:
        if type(year) is not int or year not in self.years:
            raise ValueError('year outside evaluated plan')
        with localcontext(_ACCOUNTING_CONTEXT):
            return aggregate_income(*(s.portfolio.income for s in self.steps if s.action.day.year == year))


def _calendar(plan):
    entries = [(a.day,a.through or a.day,a.instrument,a.account,a.event) for a in plan.other_acquisitions]
    for s in plan.steps:
        for instrument, action in zip(INSTRUMENTS,(s.equity,s.fixed_income)):
            if action.purchase:
                entries.append((s.day,s.day,instrument,'modeled_taxable','purchase'))
            if action.reinvest:
                entries.append((s.day,s.day,instrument,'modeled_taxable','reinvestment'))
    return tuple(sorted(entries))


def _window(plan, entries, day, instrument):
    complete = (day-plan.coverage_start).days >= 30 and (plan.coverage_end-day).days >= 30
    conflicts = tuple((start,end,account,event) for start,end,i,account,event in entries
                      if i == instrument and (start-day).days <= 30 and (day-end).days <= 30)
    return LossWindow(day,instrument,complete,conflicts)


def evaluate_restricted_plan(opening: SyntheticTaxablePortfolio, *, opening_cash: D,
                             plan: SyntheticLossPlan) -> RestrictedPlanResult:
    """All-or-nothing plan evaluation. No recognized loss escapes a plan that
    later conflicts. Distinct instruments may be acquired on a loss-sale date.
    Other-account events are screens only, NOT additional cash/ACB postings.
    Actual same-taxpayer taxable acquisitions during the plan must instead be
    combined into modeled ACB; pre-opening holdings must be in opening ACB.
    This function is not a real-client or annual lifetime solver adapter.
    """
    if type(plan) is not SyntheticLossPlan or type(opening) is not SyntheticTaxablePortfolio:
        raise ValueError('explicit restricted synthetic plan and portfolio required')
    entries = _calendar(plan)
    with localcontext(_ACCOUNTING_CONTEXT):
        money(opening_cash)
        cash = opening_cash
        result = []
        for s in plan.steps:
            cash += s.cash_delta
            if cash < Z:
                raise InsufficientPortfolioCash('external cash withdrawal exceeds opening cash')
            windows = tuple(_window(plan,entries,s.day,i) for i in INSTRUMENTS)
            eligible = frozenset(w.instrument for w in windows if w.eligible)
            try:
                step = _step_taxable_portfolio(opening,opening_cash=cash,equity=s.equity,
                                               fixed_income=s.fixed_income,eligible=eligible)
            except UnsupportedPoolLossSale as exc:
                w = next(w for w in windows if w.instrument == exc.instrument)
                raise RestrictedLossConflict(w,str(exc)) from exc
            result.append(DatedPortfolioResult(s,step,windows))
            opening,cash = step.closing,step.closing_cash
        if any(a.account == 'taxpayer_other_taxable' and a.event == 'acquisition'
               and plan.steps[0].day <= a.day <= plan.steps[-1].day
               for a in plan.other_acquisitions):
            raise UnsupportedExternalTaxableAcquisition(
                'same-taxpayer taxable acquisitions during modeled steps must be posted to combined identical-property ACB')
        return RestrictedPlanResult(plan,tuple(result))


@dataclass(frozen=True)
class RestrictedYearAssessment:
    year: int
    investment_income: InvestmentIncome
    opening_loss_balance: D
    assessment: AnnualIncomeResult


def assess_restricted_years(result: RestrictedPlanResult, *, provider: ParameterProvider,
                            starting_loss_balance: D, annual_inputs: dict[int,dict]) -> tuple[RestrictedYearAssessment,...]:
    """Assess every plan year in chronological order; net gains/losses once per
    calendar year. Opening loss balance is already normalized to 50% inclusion.
    No carrybacks, special losses, death rules, AMT or FTC in this adapter.
    Greedy ordinary prior-loss claim matches the existing annual engine policy.
    All taxable portfolio dispositions/distributions must be in this plan; other
    acquisitions are screens, not separate taxable portfolios or income sources.
    Tax assessments only: caller must settle taxes in a separate cash ledger.
    """
    if type(result) is not RestrictedPlanResult or not isinstance(provider,ParameterProvider):
        raise ValueError('evaluated plan and parameter provider required')
    if type(annual_inputs) is not dict or any(type(y) is not int for y in annual_inputs) or set(annual_inputs) != set(result.years):
        raise ValueError('exactly one annual income input mapping per plan year required')
    if result.plan.coverage_start > date(result.years[0],1,1) or result.plan.coverage_end < date(result.years[-1],12,31):
        raise ValueError('annual assessment requires full calendar-year coverage')
    blocked = {'year','investment_income','prior_capital_loss_balance','prior_capital_loss_claim'}
    with localcontext(_ACCOUNTING_CONTEXT):
        money(starting_loss_balance)
        balance = starting_loss_balance
        assessments = []
        for year in result.years:
            inputs = annual_inputs[year]
            if type(inputs) is not dict or blocked.intersection(inputs):
                raise ValueError('investment income, loss balance and claim are controlled by the plan')
            if inputs.get('ordinary_amt',False) or inputs.get('amt_history',()) or inputs.get('foreign_withholding_rate') is not None:
                raise ValueError('ordinary loss-plan tax adapter excludes AMT and foreign tax credit mode')
            income = result.income_for_year(year)
            with provider.activate(year):
                if D(load_parameters('investment',year)['capital_gain_inclusion']) != D('.5'):
                    raise ValueError('restricted carryforward requires constant 50% inclusion')
                kwargs = dict(inputs,year=year,investment_income=income,prior_capital_loss_balance=balance)
                base = annual_income(**kwargs)
                claim = min(balance,base.investment.taxable_capital_gain,base.taxable_income)
                assessment = annual_income(**kwargs,prior_capital_loss_claim=claim) if claim else base
            assessments.append(RestrictedYearAssessment(year,income,balance,assessment))
            balance = assessment.investment.closing_loss_balance
        return tuple(assessments)
