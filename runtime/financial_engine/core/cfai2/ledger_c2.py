"""Coherent opening transactions and closing checks for Release B.
Property is a distinct illiquid asset; its debts are in the original debt ledger.
No implicit draw or rental property sale to cure a deficit.
"""
from dataclasses import asdict,replace
from decimal import Decimal as D
from cfai.annual_state import DebtState, full_year_coverage
from cfai.annual_income import annual_income
from cfai.ledger import cents,grow_balance
from cfai.investments import Position
from .financing_b import *
from .assets import split
from .preferences import REGISTRY

class FinancingLedger:
    def __init__(self,q,plan,pp,path,*,cost_bps=0):
        self.cost_bps=cost_bps
        self.q=q;self.plan=plan;self.f=validate_plan(q,plan);self.pp=pp;self.path=path
        self.facility=q.preferences.secured_credit if self.f.credit else None
        self.terms=q.preferences.property_opportunity if self.f.rental else None
        self.home_id=q.retirement.source.client_profile.residence.mortgage.id if q.retirement.source.client_profile.residence and q.retirement.source.client_profile.residence.mortgage else None
        self.property=None;self.cumulative=Z;self.borrowed_assets=set();self.trace_valid=bool(self.facility and not self.facility.opening_balance and self.f.credit.income_purpose_confirmed);self.prev_funded=True
        self.price=self.terms.purchase_price if self.terms else Z
        self.attempt_credit=False;self.attempt_property=False;self.trace=[];self.rental_arrears=Z
    def _debt(self,s,id):return next((d for d in s.debts if d.id==id),None)
    def _balance(self,s,id):
        d=self._debt(s,id);return d.balance if d else Z
    def _with_debt(self,s,d):
        return replace(s,debts=tuple(d if old.id==d.id else old for old in s.debts) if self._debt(s,d.id) else s.debts+(d,))
    def _coverage(self,x):
        if x.cpp_projection is not None:return x.cpp_projection.coverage
        return full_year_coverage(age_at_year_end=x.retirement.age_at_year_end,receiving_cpp=x.retirement.cpp>0,elected_stop_cpp=x.elected_stop_cpp,has_earnings=bool(x.employment_income or x.business_net_income>0))
    def _margin(self,s,x, *, add_rent=Z,add_cost=Z,new_debt=None, reserve=Z, stressed_credit=None):
        # Uses opening observable income/contract terms and BASE rental estimates;
        # no realized market returns, vacancy shock or future scenario data.
        with self.pp.activate(s.registered.year):
            tax=annual_income(employment_income=x.employment_income,business_net_income=x.business_net_income,other_ordinary_income=Z,cpp_coverage=self._coverage(x),self_employed_ei_opt_in=x.self_employed_ei_opt_in,employment_pensionable_earnings=x.employment_pensionable_earnings,employment_insurable_earnings=x.employment_insurable_earnings,cpp_projection=x.cpp_projection,retirement=x.retirement,year=s.registered.year,ordinary_amt=True,amt_history=s.amt_history)
        debt=sum((debt_ref(d)[0] for d in s.debts),Z)
        if new_debt:debt+=debt_ref(new_debt)[0]
        if stressed_credit is not None:
            d=self._debt(s,self.facility.facility_id)
            debt-=debt_ref(d)[0] if d else Z
            debt+=stressed_credit
        if self.property:
            # Joint screen: stress an already-held rental mortgage as well, so
            # a later HELOC draw cannot bypass the combined rate shock.
            d=self._debt(s,PROPERTY_DEBT)
            if d and d.balance:
                stress=min(ONE,d.annual_rate+self.f.rate_stress)
                debt-=debt_ref(d)[0]
                debt+=min(d.balance+cents(d.balance*stress),monthly_payment(d.balance,stress,max(1,d.mortgage.amortization_months))*12)
            add_rent+=self.path.nominal(self.terms.annual_gross_rent,s.registered.year)*(ONE-self.terms.annual_vacancy)
            add_cost+=self.path.nominal(self.terms.annual_operating_cost,s.registered.year)
        # Rent recognition is deliberately reduced and does not assume tax breaks.
        # Treat recognized rent as half-net before tax by default; screen only.
        return cents(x.employment_income+x.business_net_income+x.retirement.gross-tax.total_personal_charges-x.essential_expenses-x.discretionary_expenses-debt+cents(add_rent*self.f.rent_recognition)-add_cost-max(Z,reserve-s.cash))
    def prepare(self,state,x,portfolio,earmark,reserve,target,cal,year):
        cond=self.f.conditions.get(year,YearConditions()); f=self.f;opening_cash=state.cash;opening_taxable=state.taxable.value;opening_liabilities=state.liabilities;before=state.comprehensive_net_worth+(self.property.value if self.property else Z)
        j=dict(year=year,opening_household_net_worth=before,property_opening_value=self.property.value if self.property else Z,credit_draw=Z,credit_allocations={},credit_purchase_fees=Z,credit_status='not_requested',property_status='not_requested',property_purchase=None,acquisition_cost=Z)
        if cond.home_appreciation is not None:x=replace(x,home_appreciation=cond.home_appreciation)
        # Existing and new facilities use a yearly floating contract rate; overrides
        # are opening-year observed rates. No redrawing to pay unpaid interest.
        if self.facility:
            cp=f.credit; fac=self.facility; existing=self._debt(state,fac.facility_id)
            b=existing.balance if existing else Z
            rate=cond.credit_rate if cond.credit_rate is not None else fac.annual_rate
            if existing:
                state=self._with_debt(state,replace(existing,annual_rate=rate,scheduled_payment=cents(b*rate)+min(b,cp.annual_principal_payment)))
            head=credit_headroom(fac,state.home_value,self._balance(state,self.home_id),b,self.cumulative)
            j.update(credit_opening=b,credit_rate=rate,credit_opening_headroom=head)
        # Property acquisition first, from own cash only; HELOC cannot finance a down payment.
        if self.terms and not self.property:
            rp=f.rental;t=self.terms
            if year>=rp.earliest_year and (not self.attempt_property or rp.retry_if_blocked):
                self.attempt_property=True
                base_other=t.closing_costs-ltt(t.purchase_price); other=self.path.nominal(base_other,year)
                rate=cond.mortgage_quote if cond.mortgage_quote is not None else t.annual_mortgage_rate
                property_reserve=self.path.nominal(t.initial_reserve,year)
                quote=rental_quote(t,rp,self.price,other,rate,property_reserve)
                if cond.renewal_rate is not None and quote['debt']:
                    quote['debt']=replace(quote['debt'],mortgage=replace(quote['debt'].mortgage,renewal_rate=cond.renewal_rate))
                stressed=None
                if quote['debt']:
                    d=quote['debt']; sr=min(ONE,rate+f.rate_stress)
                    stressed=replace(d,annual_rate=sr,mortgage=replace(d.mortgage,monthly_payment=monthly_payment(d.balance,sr,d.mortgage.amortization_months),renewal_rate=max(d.mortgage.renewal_rate,sr)))
                margin=self._margin(state,x,add_rent=self.path.nominal(t.annual_gross_rent,year)*(ONE-t.annual_vacancy),add_cost=self.path.nominal(t.annual_operating_cost,year),new_debt=stressed,reserve=reserve+property_reserve)
                j['property_quote']={k:v for k,v in quote.items() if k!='debt'};j['property_stressed_annual_margin']=margin
                if not self.prev_funded or state.tax_arrears or state.payroll_arrears or state.business_arrears:j['property_status']='blocked_existing_distress'
                elif self.price<=Z:j['property_status']='blocked_nonpositive_price'
                elif state.cash<reserve+quote['required_cash']:j['property_status']='blocked_insufficient_cash'
                elif margin<f.minimum_annual_margin:j['property_status']='blocked_stressed_affordability'
                else:
                    paid=quote['down_payment']+quote['closing_costs'];state=replace(state,cash=state.cash-paid)
                    if quote['debt']:state=self._with_debt(state,quote['debt'])
                    self.property=RentalHolding(year,self.price,self.price+quote['closing_costs'],self.price,quote['closing_costs'],property_reserve,quote['mortgage'])
                    # Consume earmarked savings before other excess cash; reserve remains cash.
                    earmark=max(Z,earmark-paid);j.update(property_status='acquired',property_purchase={k:v for k,v in quote.items() if k!='debt'},acquisition_cost=quote['closing_costs'],property_financing_status=t.financing_status)
            else:j['property_status']='waiting_or_attempt_finished'
        elif self.property:j['property_status']='held'
        if self.property:
            reserve+=self.path.nominal(self.terms.initial_reserve,year)
            # Earmarked property funds are released after acquisition (single property only).
            j['property_earmark_released_after_purchase']=earmark;earmark=Z
            debt=self._debt(state,PROPERTY_DEBT)
            if debt and cond.renewal_rate is not None:
                state=self._with_debt(state,replace(debt,mortgage=replace(debt.mortgage,renewal_rate=cond.renewal_rate)))
        if self.facility:
            cp=f.credit;fac=self.facility;b=self._balance(state,fac.facility_id);rate=j['credit_rate']
            if cp.draw and not self.cumulative and year>=cp.draw_year and (not self.attempt_credit or cp.retry_if_blocked):
                self.attempt_credit=True
                head=credit_headroom(fac,state.home_value,self._balance(state,self.home_id),b,self.cumulative)
                # Exact use of proceeds, no cash posting or circular financing.
                weights={k:w for k,w in target.items() if w}
                eligible_income_assets=all(cal.assets[cal.ids.index(k)].distribution_yield>0 for k in weights)
                stress=min(ONE,rate+f.rate_stress);total=b+cp.draw
                margin=self._margin(state,x,reserve=reserve,stressed_credit=cents(total*stress)+min(total,cp.annual_principal_payment))
                j['credit_stressed_annual_margin']=margin
                if not self.prev_funded or state.tax_arrears or state.payroll_arrears or state.business_arrears:j['credit_status']='blocked_existing_distress'
                elif cp.draw>head:j['credit_status']='blocked_credit_or_collateral_limit'
                elif state.cash<reserve:j['credit_status']='blocked_reserve'
                elif margin<f.minimum_annual_margin:j['credit_status']='blocked_stressed_affordability'
                elif not eligible_income_assets:j['credit_status']='blocked_nonincome_target'
                else:
                    buys=split(cp.draw,weights)
                    fees={k:cents(v*D(self.cost_bps)/10000) for k,v in buys.items()};fee=sum(fees.values(),Z)
                    portfolio={k:Position(v.value+buys.get(k,Z)-fees.get(k,Z),v.acb+buys.get(k,Z)) for k,v in portfolio.items()}
                    state=replace(state,taxable=Position(state.taxable.value+cp.draw-fee,state.taxable.acb+cp.draw))
                    j['credit_purchase_fees']=fee
                    state=self._with_debt(state,DebtState(fac.facility_id,total,rate,cents(total*rate)+min(total,cp.annual_principal_payment)))
                    self.cumulative+=cp.draw;self.borrowed_assets={k for k,v in buys.items() if v};j.update(credit_status='drawn',credit_draw=cp.draw,credit_allocations=buys)
            elif self.cumulative or b:j['credit_status']='outstanding_or_repaid'
            else:j['credit_status']='waiting_or_zero_draw'
        # Check both opening transitions, including illiquid property value.
        opened=state.comprehensive_net_worth+(self.property.value if self.property else Z)
        j['opening_transaction_wealth_error']=opened-(before-j['acquisition_cost']-j['credit_purchase_fees'])
        purchase=j['property_purchase']; cash_paid=purchase['down_payment']+purchase['closing_costs'] if purchase else Z; loan=purchase['mortgage'] if purchase else Z
        j['opening_transaction_cash_paid']=cash_paid;j['opening_transaction_cash_error']=state.cash-(opening_cash-cash_paid);j['opening_transaction_debt_error']=state.liabilities-(opening_liabilities+loan+j['credit_draw']);j['opening_transaction_investment_error']=state.taxable.value-(opening_taxable+j['credit_draw']-j['credit_purchase_fees'])
        if any(j[k] for k in ('opening_transaction_wealth_error','opening_transaction_cash_error','opening_transaction_debt_error','opening_transaction_investment_error')) or earmark>state.cash:raise ArithmeticError('financing opening bridge')
        gross=cost=ri=hi=Z
        if self.property:
            vacancy=cond.vacancy if cond.vacancy is not None else self.terms.annual_vacancy
            gross=cents(self.path.nominal(self.terms.annual_gross_rent,year)*(ONE-vacancy))
            cost=self.path.nominal(self.terms.annual_operating_cost,year)+cond.extra_current_maintenance
            debt=self._debt(state,PROPERTY_DEBT);ri=debt_ref(debt)[1] if debt else Z
            j.update(rental_vacancy=vacancy,rental_gross=gross,rental_current_cost=cost,rental_reference_interest=ri)
        if self.facility:
            debt=self._debt(state,self.facility.facility_id)
            if debt and self.trace_valid and self.cumulative:hi=debt_ref(debt)[1]
            j['credit_reference_interest']=debt_ref(debt)[1] if debt else Z
        # All actual rental cash flows enter the annual tax/cash solver.
        x=replace(x,cash_reserve=reserve)
        return state,x,portfolio,earmark,reserve,j,gross,cost,ri,hi
    def check_claims(self,j,commit,liquid,result,journal,ri,hi):
        # Never claim capitalized/unpaid financing interest. If any financed pool
        # is sold or returns capital, suspend the whole line-22100 claim pending
        # legal tracing. This is a conservative scope restriction, not tax advice.
        records=journal['debt_records'];rm=records.get(PROPERTY_DEBT);cm=records.get(self.facility.facility_id) if self.facility else None
        lost=bool(self.borrowed_assets and any(commit.steps[k].sale or liquid.markets[k].distributions.return_of_capital for k in self.borrowed_assets))
        if cm and cm['scheduled_paid']<cm['interest']:lost=True
        r2=Z if rm and (rm['scheduled_paid']!=rm['scheduled_due'] or rm['interest']!=ri) else ri
        h2=Z if lost or cm and cm['scheduled_paid']<cm['scheduled_due'] else hi
        return r2,h2,lost
    def finish(self,state,result,j,journal,liquid,commit,ri,hi,lost,year):
        cond=self.f.conditions.get(year,YearConditions());old_property=self.property.value if self.property else Z;growth=Z
        if self.property:
            appreciation=cond.rental_appreciation if cond.rental_appreciation is not None else self.f.rental.appreciation
            value=grow_balance(self.property.value,appreciation);growth=value-self.property.value;self.property=replace(self.property,value=value)
        elif self.terms:
            appreciation=cond.rental_appreciation if cond.rental_appreciation is not None else self.f.rental.appreciation;self.price=grow_balance(self.price,appreciation)
        if lost:self.trace_valid=False
        # A forced sale of freshly financed assets is not an admissible investment
        # strategy even if the annual cash solver can fund the obligations.
        conflict=bool(j['credit_draw'] and result.gross_taxable_sale and any(commit.steps[k].sale for k in self.borrowed_assets))
        j['draw_liquidation_conflict']=conflict
        j.update(rental_value=self.property.value if self.property else Z,rental_acb=self.property.acb if self.property else Z,rental_appreciation=growth,rental_mortgage_balance=self._balance(result.closing,PROPERTY_DEBT),rental_interest_claimed=ri,credit_interest_claimed=hi,trace_valid=self.trace_valid,credit_cumulative_draw=self.cumulative)
        if self.property:
            rec=journal['debt_records'].get(PROPERTY_DEBT,{});interest=rec.get('interest',Z);paid=rec.get('scheduled_paid',Z);due=rec.get('scheduled_due',Z)
            noi=j['rental_gross']-j['rental_current_cost'];self.rental_arrears=journal['rental_arrears_closing']
            d=self._debt(result.closing,PROPERTY_DEBT);stressed_debt=Z
            if d and d.balance:stressed_debt=monthly_payment(d.balance,min(ONE,d.annual_rate+self.f.rate_stress),max(1,d.mortgage.amortization_months))*12
            stressed_rent=cents(self.path.nominal(self.terms.annual_gross_rent,year)*(ONE-min(ONE,j['rental_vacancy']+D('.15'))))
            j.update(rental_noi=noi,rental_operating_paid=journal['rental_operating_paid'],rental_operating_arrears=self.rental_arrears,rental_net_taxable=noi-ri,rental_interest_incurred=interest,rental_interest_claim_deferred=interest-ri,rental_mortgage_payment=paid,rental_mortgage_principal_paid=max(Z,paid-interest),rental_contract_cash_flow_before_personal_tax=noi-paid,rental_cash_flow_before_personal_tax=j['rental_gross']-journal['rental_operating_paid']-paid,rental_stressed_annual_cash_flow=stressed_rent-j['rental_current_cost']-stressed_debt,rental_ltv=j['rental_mortgage_balance']/self.property.value if self.property.value else None,rental_debt_service_coverage=noi/due if due else None,rental_equity=self.property.value-j['rental_mortgage_balance'])
        breach=False
        if self.facility:
            fac=self.facility;cb=self._balance(result.closing,fac.facility_id);prior=self._balance(result.closing,self.home_id);home=result.closing.home_value;rec=journal['debt_records'].get(fac.facility_id,{})
            breach=bool(cb and (cb>fac.approved_limit or cb>home*D('.65') or prior+cb>home*min(fac.max_combined_ltv,D('.65'))))
            j.update(credit_closing=cb,credit_interest_incurred=rec.get('interest',Z),credit_interest_claim_deferred=rec.get('interest',Z)-hi,credit_scheduled_paid=rec.get('scheduled_paid',Z),credit_principal_paid=max(Z,rec.get('scheduled_paid',Z)-rec.get('interest',Z))+dict(result.debt_extra_payments).get(fac.facility_id,Z),credit_combined_ltv=(prior+cb)/home if home else None,credit_collateral_breach=breach,credit_headroom_closing=credit_headroom(fac,home,prior,cb,self.cumulative),credit_stress_annual_interest=cents(cb*min(ONE,j['credit_rate']+self.f.rate_stress)))
        total=result.closing.comprehensive_net_worth+(self.property.value if self.property else Z)
        # Independent extended bridge: original annual change + acquisition cost + property growth.
        expected=j['opening_household_net_worth']-j['acquisition_cost']-j['credit_purchase_fees']+(result.closing.comprehensive_net_worth-state.comprehensive_net_worth)+growth
        assets=total+result.closing.liabilities
        j.update(closing_household_net_worth=total,closing_total_assets=assets,closing_total_liabilities=result.closing.liabilities,rental_share_of_assets=(self.property.value/assets if self.property and assets else Z),combined_wealth_error=total-expected,combined_cash_error=result.cash_reconciliation_error)
        if j['combined_wealth_error'] or j['combined_cash_error']:raise ArithmeticError('extended household bridge')
        self.prev_funded=result.fully_funded and not result.reserve_shortfall and not breach and not conflict
        self.trace.append(j)
