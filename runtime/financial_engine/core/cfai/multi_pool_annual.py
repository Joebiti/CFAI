"""Opt-in synthetic annual adapter. The legacy tax/cash solver stays authoritative.
Only two distinct synthetic taxable instruments, with all acquisitions/dispositions
on Dec 31; distributions paid in cash; no affiliated, identical registered or
other taxable holdings/acquisitions/rights. Opening lots were last acquired >30
calendar days before first settlement. This is a stipulated fictional policy,
not inferred eligibility for actual clients. Optional restricted ordinary AMT;
no death or FTC coverage.
"""
from dataclasses import dataclass, replace
from decimal import Decimal as D, localcontext
from datetime import date
from .annual_state import AnnualState, AnnualInputs, AnnualPolicy, AnnualResult, _annual_step
from .multi_pool import (SyntheticTaxablePortfolio, PoolAction, PortfolioStep,
                         UnsupportedZeroValuePool, _ACCOUNTING_CONTEXT)
from .restricted_losses import (SyntheticLossPlan, DatedPoolAction, POLICY, evaluate_restricted_plan)
from .investments import Position, InvestmentStep, Distributions, Z, money
from .ledger import cents
from .parameters import ACTIVE, ParameterProvider, load_parameters
from .economics import portfolio_return, EconomicPath

ANNUAL_POLICY = 'synthetic_distinct_instruments_dec31_only_no_other_acquisitions_v1'
ONE=D(1)

@dataclass(frozen=True)
class AnnualPoolMarket:
    equity: PoolAction
    fixed_income: PoolAction
    target_equity: D
    def __post_init__(self):
        if not isinstance(self.target_equity,D) or not self.target_equity.is_finite() or not Z<=self.target_equity<=ONE:
            raise ValueError('explicit equity target in [0,1] required')
        for action in (self.equity,self.fixed_income):
            if type(action) is not PoolAction or any((action.sale,action.purchase,action.reinvest,action.sale_fee)):
                raise ValueError('market inputs cannot contain transactions')

@dataclass(frozen=True)
class AnnualMultiPoolResult:
    annual: AnnualResult
    portfolio: PortfolioStep
    target_equity: D
    settlement_date: date
    assumption: str
    terminal_cash_retention: bool = False
    @property
    def closing(self): return self.portfolio.closing
    @property
    def allocation_error(self):
        v=self.closing.market_value
        return self.closing.equity.value/v-self.target_equity if v else None


def _aggregate(p: PortfolioStep) -> InvestmentStep:
    """Aggregate reporting bridge only. Never used to price or allocate a sale."""
    a,b=p.equity.step,p.fixed_income.step
    return InvestmentStep(Position(p.closing.market_value,p.closing.total_acb),p.income,
                          p.price_change,p.distributions,a.reinvested+b.reinvested,
                          a.purchase+b.purchase,a.sale+b.sale,p.sale_fees,
                          a.acb_sold+b.acb_sold,a.roc_gain+b.roc_gain)

@dataclass(frozen=True)
class _Adapter:
    opening: SyntheticTaxablePortfolio
    market: AnnualPoolMarket
    year: int
    @property
    def marks(self):
        return (cents(self.opening.equity.value*(ONE+self.market.equity.price_return)),
                cents(self.opening.fixed_income.value*(ONE+self.market.fixed_income.price_return)))
    @property
    def sale_capacity(self): return sum(self.marks,Z)
    def portfolio(self, *, sale=Z, purchase=Z):
        money(sale,purchase)
        if sale and purchase: raise ValueError('no same-settlement sale and purchase')
        e,b=self.marks; t=e+b
        if sale>t: raise ValueError('sale exceeds marked portfolio')
        # Allocate cash flow toward target, clamped by available assets/cash.
        # No discretionary sale solely for rebalancing. Target may remain unmet.
        e_sale=min(e,sale,max(Z,sale-b,e-cents((t-sale)*self.market.target_equity))) if sale else Z
        e_buy=min(purchase,max(Z,cents((t+purchase)*self.market.target_equity)-e)) if purchase else Z
        if purchase:
            # If only one instrument is investable, use it rather than erase
            # stranded cost basis or invent quantity recovery. Both blocked -> fail.
            e_block=self.opening.equity_unpriced or bool(not e and (self.opening.equity.value or self.opening.equity.acb))
            b_block=self.opening.fixed_income_unpriced or bool(not b and (self.opening.fixed_income.value or self.opening.fixed_income.acb))
            if e_block and b_block: raise UnsupportedZeroValuePool('both instruments unpriced')
            if e_block: e_buy=Z
            if b_block: e_buy=purchase
        a=replace(self.market.equity,sale=e_sale,purchase=e_buy)
        b_act=replace(self.market.fixed_income,sale=sale-e_sale,purchase=purchase-e_buy)
        day=date(self.year,12,31)
        # By construction, consecutive annual settlements are >30 days apart,
        # and other acquisitions are stipulated absent. No same-day acquisition
        # on loss-sale days. Use the existing complete-calendar evaluator.
        plan=SyntheticLossPlan(date(self.year,12,1),date(self.year+1,1,30),
                               (DatedPoolAction(day,a,b_act),),(),POLICY)
        # Actual cash sufficiency checked by shared annual solver, including tax,
        # payroll, reserve and contributions. Escrow only permits this trial
        # to express the investment postings; never posted as actual cash.
        return evaluate_restricted_plan(self.opening,opening_cash=purchase,plan=plan).steps[0].portfolio
    def evaluate(self, *, sale=Z,purchase=Z): return _aggregate(self.portfolio(sale=sale,purchase=purchase))


def annual_multi_pool_step(s: AnnualState,x: AnnualInputs,policy: AnnualPolicy=AnnualPolicy(), *,
                           portfolio: SyntheticTaxablePortfolio,market: AnnualPoolMarket,
                           assumption: str,parameter_provider: ParameterProvider) -> AnnualMultiPoolResult:
    if assumption!=ANNUAL_POLICY: raise ValueError('explicit fictional annual transaction policy required')
    if type(portfolio) is not SyntheticTaxablePortfolio or type(market) is not AnnualPoolMarket:
        raise ValueError('explicit portfolio and market required')
    if not isinstance(parameter_provider,ParameterProvider) or ACTIVE.get() is not None:
        raise ValueError('explicit unscoped parameter provider required')
    if x.foreign_withholding_rate is not None:
        raise NotImplementedError('multi-pool adapter excludes FTC')
    if s.amt_history and not x.ordinary_amt:
        raise ValueError('explicit ordinary AMT mode required for carryover')
    if x.taxable_price_return or x.distributions.total or x.taxable_loss_eligible:
        raise ValueError('legacy taxable inputs cannot be combined with multi-pool inputs')
    if s.taxable!=Position(portfolio.market_value,portfolio.total_acb):
        raise ValueError('opening portfolio totals disagree with annual state')
    year=s.registered.year
    if x.next_limits!=parameter_provider.limits(year+1): raise ValueError('next-year limits disagree with parameter scenario')
    with localcontext(_ACCOUNTING_CONTEXT),parameter_provider.activate(year) as snapshot:
        if D(load_parameters('investment',year)['capital_gain_inclusion'])!=D('.5'):
            raise NotImplementedError('constant 50% inclusion required')
        adapter=_Adapter(portfolio,market,year)
        result=_annual_step(s,x,policy,_taxable_adapter=adapter)
        result=replace(result,parameter_digest=snapshot.digest,parameter_status=snapshot.status,
                       economic_digest=x.economic_digest,gains_method=x.gains_method)
        committed=adapter.portfolio(sale=result.gross_taxable_sale,purchase=result.investment_result.purchase)
        if _aggregate(committed)!=result.investment_result or result.closing.taxable!=Position(committed.closing.market_value,committed.closing.total_acb):
            raise ArithmeticError('committed investment postings disagree with annual solver')
        return AnnualMultiPoolResult(result,committed,market.target_equity,date(year,12,31),assumption)


def apply_multi_pool_economics(s: AnnualState,x: AnnualInputs,path: EconomicPath,*,portfolio: SyntheticTaxablePortfolio,equity: D):
    """Separate ex-distribution returns; same registered and cash conventions."""
    if x.economic_digest is not None or x.registered_return or x.taxable_price_return or x.distributions.total:
        raise ValueError('economic inputs must be zero placeholders')
    y=path.at(s.registered.year); a=path.assumptions
    reg=portfolio_return(a,y,equity,taxable=False)
    def action(p,weight):
        r=portfolio_return(a,y,weight,taxable=True); v=p.value
        dist=Distributions(interest=cents(v*r.interest_yield),eligible_dividends=cents(v*r.eligible_yield),foreign_income=cents(v*r.foreign_yield))
        marked=cents(v*(ONE+r.net))-dist.total
        if marked<0:
            from .economics import UnsupportedEconomicRounding
            raise UnsupportedEconomicRounding('instrument distributions exceed total return value')
        with localcontext() as ctx:
            ctx.prec=40; price=marked/v-ONE if v else r.price
        return PoolAction(price,dist)
    market=AnnualPoolMarket(action(portfolio.equity,ONE),action(portfolio.fixed_income,Z),equity)
    return replace(x,registered_return=reg.net,other_cash_income=x.other_cash_income+cents(s.cash*a.cash_yield),economic_digest=path.digest),market

@dataclass(frozen=True)
class MultiPoolLifecycle:
    rows: tuple
    investments: tuple[AnnualMultiPoolResult,...]
    assumption: str
    # This lifecycle does not itself compute terminal valuation or objectives.


def project_multi_pool_lifecycle(profile,strategy,context,path,provider,*,opening: SyntheticTaxablePortfolio,
                                 assumption: str,end_age=95,hold_terminal_cash=False) -> MultiPoolLifecycle:
    """Synthetic lifecycle; optionally retain residual taxable cash on final day.
    Separate pool state carried year-to-year. No return of partial results on
    exception, no change to ordinary lifecycle or legacy report schema.
    """
    from .lifecycle import project_lifecycle
    if assumption!=ANNUAL_POLICY or type(opening) is not SyntheticTaxablePortfolio:
        raise ValueError('explicit synthetic policy and opening positions required')
    if type(hold_terminal_cash) is not bool: raise ValueError('explicit terminal cash retention switch required')
    if context.foreign_withholding_rate is not None:
        raise NotImplementedError('multi-pool lifecycle excludes FTC')
    portfolio=opening
    trace=[]
    def settle(s,x,policy,eq):
        nonlocal portfolio
        x,market=apply_multi_pool_economics(s,x,path,portfolio=portfolio,equity=eq)
        # A hypothetical same-day full liquidation has no reason to purchase
        # taxable instruments with residual cash immediately before selling.
        # Leave that cash uninvested; no extra return, fee, deduction or tax.
        # Diagnostic annual-only mode retains the original allocation policy.
        final=hold_terminal_cash and s.registered.year==profile.birth_year+end_age
        if final: policy=replace(policy,taxable_surplus_share=Z)
        result=annual_multi_pool_step(s,x,policy,portfolio=portfolio,market=market,assumption=assumption,parameter_provider=provider)
        if final: result=replace(result,terminal_cash_retention=True)
        trace.append(result)
        portfolio=result.closing
        return result.annual
    with localcontext(_ACCOUNTING_CONTEXT):
        rows=project_lifecycle(profile,strategy,context,path,provider,end_age=end_age,_synthetic_settle=settle)
    if len(rows)!=len(trace) or any(row.annual!=entry.annual for row,entry in zip(rows,trace)):
        raise ArithmeticError('lifecycle/portfolio trace mismatch')
    return MultiPoolLifecycle(rows,tuple(trace),assumption)
