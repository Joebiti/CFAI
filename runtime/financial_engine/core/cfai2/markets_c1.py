"""C.1 restricted annual taxable transaction cost sensitivity.
Purchase budget includes capitalized purchase fees; market value receives net
principal. Sale fees reduce cash and gain. Automatic reinvestment, opening
purchases, credit-draw purchases, registered turnover and terminal proxy costs
are excluded. No changes to the frozen B.1 adapter.
"""
from .release_a import *
from .markets_b1 import stress_market, LiquidAdapter, StressCommit
from .markets_b1 import HouseholdAdapter as PriorHousehold


class HouseholdAdapter(PriorHousehold):
    def __init__(self,*args,cost_bps=0,**kwargs):
        super().__init__(*args,**kwargs)
        if type(cost_bps) is not int or not 0<=cost_bps<=100:raise ValueError('cost bps must be integer 0–100')
        self.cost_bps=cost_bps
    def fee(self,amount):return cents(amount*D(self.cost_bps)/10000)

    def settle(self,*,sale=Z,purchase=Z,gic_purchase=Z):
        money(sale,purchase,gic_purchase)
        if sale>self.sale_capacity:raise ValueError('liquid withdrawal exceeds available balance')
        sells,buys=self.liquid.orders(sale,purchase,self.rebalance);steps={};excluded={};worthless={}
        for k,p in self.liquid.opening.items():
            dist=self.liquid.markets[k].distributions;reinvest=self.liquid.reinvested[k];buy=buys[k];sell=sells[k]
            # Ordinary tax kernel computes the sale/ROC before any new purchase.
            sale_fee=self.fee(sell); buy_fee=self.fee(buy)
            base=investment_step(p,price_return=self.liquid.prices[k],distributions=dist,sale=sell,sale_fee=sale_fee,loss_eligible=True)
            loss=max(Z,base.acb_sold-sell+sale_fee)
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
            step=replace(base,closing=Position(base.closing.value+buy-buy_fee+reinvest,basis+buy+reinvest),price_change=base.price_change-buy_fee,income=replace(base.income,realized_capital_gain=base.income.realized_capital_gain+denied),purchase=buy,reinvested=reinvest)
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
