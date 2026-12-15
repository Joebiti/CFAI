"""Adverse-price settlement for fictional distinct pools, not actual loss tax advice.
Cap fees at the value available; shrink cash/reinvested distributions proportionally
only when the gross total-return budget cannot support them. Preserve total return.
Permanently exclude unsupported same-settlement losses rather than create a tax benefit.
"""
from .release_a import *
from .release_a import HouseholdAdapter as PriorHousehold, LiquidAdapter as PriorLiquid


def stress_market(opening,rate,fee,dist,reinvested=Z):
    money(opening.value,dist.total,reinvested)
    if rate< -ONE or not rate.is_finite() or not Z<=fee<=ONE or not Z<=reinvested<=dist.total:raise ValueError('invalid economic inputs')
    effective_fee=min(fee,ONE+rate)
    available=cents(opening.value*(ONE+rate-effective_fee))
    original=dist.total
    if original>available:
        values={f.name:getattr(dist,f.name) for f in fields(Distributions)}
        dist=Distributions(**proportional(available,values))
        reinvested=cents(reinvested*available/original)
    return Market(rate,effective_fee,dist),reinvested,dict(distribution_reduction=original-dist.total,fee_reduction=cents(opening.value*(fee-effective_fee)))

class LiquidAdapter(PriorLiquid):
    def __init__(self,opening,markets,target,reinvested,*,policy):
        if policy!=SYNTHETIC_POLICY or set(opening)!=set(markets) or set(opening)!=set(reinvested):raise ValueError('explicit matching holdings and market inputs required')
        self.opening=dict(sorted(opening.items()));self.markets=markets;self.target=weights_check(target,opening);self.reinvested=reinvested;self.marks={};self.prices={}
        for k,p in self.opening.items():
            m=markets[k];marked=cents(p.value*(ONE+m.total_return-m.fee))-m.distributions.total
            if marked<0 or not Z<=reinvested[k]<=m.distributions.total:raise ValueError('invalid stress distribution budget')
            self.marks[k]=marked
            with localcontext() as c:
                c.prec=40;self.prices[k]=marked/p.value-ONE if p.value else Z

@dataclass(frozen=True)
class StressCommit(Commit):
    tax_loss_benefit_excluded:dict
    unrecognized_worthless_basis:dict

class HouseholdAdapter(PriorHousehold):
    def settle(self,*,sale=Z,purchase=Z,gic_purchase=Z):
        money(sale,purchase,gic_purchase)
        if sale>self.sale_capacity:raise ValueError('liquid withdrawal exceeds available balance')
        sells,buys=self.liquid.orders(sale,purchase,self.rebalance);steps={};excluded={};worthless={}
        for k,p in self.liquid.opening.items():
            dist=self.liquid.markets[k].distributions;reinvest=self.liquid.reinvested[k];buy=buys[k];sell=sells[k]
            # Ordinary tax kernel computes the sale/ROC before any new purchase.
            base=investment_step(p,price_return=self.liquid.prices[k],distributions=dist,sale=sell,loss_eligible=True)
            loss=max(Z,base.acb_sold-sell)
            # Discretionary loss sales with a same-step repurchase still defer the
            # entire optional rebalance. Mandatory liquidity sales may proceed;
            # permanently forgo disputed loss benefit, no invented replacement ACB.
            denied=loss if (buy or reinvest) else Z
            if denied and self.rebalance:raise UnsupportedLossSale('discretionary same-step loss sale deferred')
            basis=base.closing.acb;drop=Z
            if not self.liquid.marks[k] and basis:
                # Zero-price synthetic pool treated as written off for planning;
                # no actual deemed disposition, no tax benefit, no old basis in new capital.
                drop=basis;basis=Z
            step=replace(base,closing=Position(base.closing.value+buy+reinvest,basis+buy+reinvest),income=replace(base.income,realized_capital_gain=base.income.realized_capital_gain+denied),purchase=buy,reinvested=reinvest)
            steps[k]=step;excluded[k]=denied;worthless[k]=drop
        payments=[g.payment(self.year) for g in self.gics];interest=sum((p['interest'] for p in payments),Z);maturity=sum((p['principal_returned'] for p in payments),Z)
        locked=tuple(g for g in self.gics if g.maturity_year>self.year)
        if gic_purchase:
            if self.terms is None:raise ValueError('GIC terms required')
            locked+=(GIC(gic_purchase,self.terms.annual_rate,self.year,self.terms.term_years),)
        holdings={k:v.closing for k,v in steps.items()};principal=sum((g.principal for g in locked),Z);total=lambda name:sum((getattr(v,name) for v in steps.values()),Z)
        closing=Position(sum((v.value for v in holdings.values()),principal),sum((v.acb for v in holdings.values()),principal))
        agg=InvestmentStep(closing,aggregate_income(*(v.income for v in steps.values()),InvestmentIncome(interest=interest)),total('price_change'),total('distributions')+interest,total('reinvested'),total('purchase')+gic_purchase,total('sale')+maturity,total('sale_fee'),total('acb_sold')+maturity,total('roc_gain'))
        before=sum((v.value for v in self.liquid.opening.values()),sum((g.principal for g in self.gics),Z))
        if agg.closing.value!=before+agg.price_change-agg.sale+agg.purchase+agg.reinvested or agg.cash_flow!=sum((v.cash_flow for v in steps.values()),Z)+interest+maturity-gic_purchase:raise ArithmeticError('combined investment bridge')
        # ACB bridge includes the explicit zero-value writeoff and ROC.
        acb0=sum((p.acb for p in self.liquid.opening.values()),sum((g.principal for g in self.gics),Z))
        roc=sum((min(p.acb,self.liquid.markets[k].distributions.return_of_capital) for k,p in self.liquid.opening.items()),Z)
        if closing.acb!=acb0-roc-agg.acb_sold+agg.purchase+agg.reinvested-sum(worthless.values(),Z):raise ArithmeticError('ACB bridge')
        return StressCommit(holdings,steps,locked,agg,interest,maturity,total('sale')-sale,total('purchase')-purchase,excluded,worthless)
