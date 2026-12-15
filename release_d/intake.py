"""Release D intake. Separate from C.3 research contracts. Fictional data only."""
from copy import deepcopy
from decimal import Decimal as D, ROUND_DOWN
import json, re
from dataclasses import asdict
from app_support import ROOT, E, load, case_row, _hash, parse
from cfai.projection import _canonical, _unique, _constant
from cfai2.preferences import InvestmentRequest, BASE_ASSETS, REGISTRY, capacity, eligibility
from cfai2.intake_c1 import preflight
from .slip_contract import stage_slip
from cfai2.release_a import Position, Shares, GICTerms, split
from cfai2.registered_gic_b1 import ReadinessPlan
from cfai2.scenarios_b1 import PilotAssumptions
from cfai2.financing_b import FinancingPolicy, RentalPlan, validate_plan, ltt
from cfai2.search_c import PolicyCandidate
from cfai2.release_c3 import evaluate
from cfai2.performance_c2 import accelerated

SCHEMA='cfai2_d_profile_v1'
CASES=tuple(f'C2-{i:02d}' for i in range(1,7))
Z=D(0)

def json_safe(x):return json.loads(_canonical(x))
def exact(value):
    if isinstance(value,bool) or not isinstance(value,(str,int)) or not re.fullmatch(r'-?\d{1,10}(\.\d{1,2})?',str(value)):raise ValueError('Enter exact dollar amounts, or percentage points, with at most two decimals.')
    return D(value)
def dollars(v):
    v=exact(v)
    if v<0:raise ValueError('Nonnegative amount required.')
    return str(v.quantize(D('.01')))
def pct(v):
    v=exact(v)
    if not 0<=v<=100:raise ValueError('Percentage must be 0–100.')
    return str(v/100)
def integer(v,lo,hi):
    if type(v)!=int or not lo<=v<=hi:raise ValueError(f'Integer between {lo} and {hi} required.')
    return v

def case_packet(case):
    if case not in CASES:raise ValueError('Unknown fictional case.')
    row=case_row(case);q,o,w,r,b,p,s=load(row)
    return json_safe(dict(schema=SCHEMA,case=case,origin='frozen_case',request=q.model_dump(mode='json'),opening={k:asdict(v) for k,v in o.items()},target=w,registered=r,baseline=b.model_dump(mode='json'),pilot=p.model_dump(mode='json'),assumptions=s.model_dump(mode='json')))

# All financial/history inputs listed explicitly. Advanced histories use full
# validated C.3 case contracts, not defaults silently inherited from a case.
MONEY=('employment','business','essential','discretionary','reserve','wealth_target','cash','rrsp','tfsa','taxable','taxable_acb','rrsp_room','tfsa_room','unused_rrsp','tfsa_previous_withdrawals','cpp','capital_loss')
DEFAULTS=dict(birth_year=1986,birth_month=6,retirement_age=65,status='employee',employment='75000',business='0',essential='30000',discretionary='6000',reserve='12000',wealth_target='1000000',cash='20000',rrsp='30000',tfsa='15000',taxable='0',taxable_acb='0',rrsp_room='10000',tfsa_room='10000',unused_rrsp='0',tfsa_previous_withdrawals='0',cpp='1000',capital_loss='0',oas_years=22,risk='moderate',stability='stable',style='passive',reserve_months=3,opportunities=list(BASE_ASSETS)+['INV02','INV14'],accounts=['rrsp','tfsa','taxable'],baseline_equity='40',baseline_rrsp='15',baseline_tfsa='15',baseline_taxable='20',baseline_debt='0',debts=[],home=None,credit=None,property=None,fhsa=None,baseline_fhsa="0",acknowledge=False)

def manual_packet(form):
    # D/D.1 exports remain importable; absence means no FHSA.
    if isinstance(form,dict) and set(form)==set(DEFAULTS)-{'fhsa','baseline_fhsa'}:form={**form,'fhsa':None,'baseline_fhsa':'0'}
    if not isinstance(form,dict) or set(form)!=set(DEFAULTS):raise ValueError('Complete the versioned questionnaire; missing or unexpected fields.')
    if form['acknowledge'] is not True:raise ValueError('Confirm fictional ordinary-history and synthetic allocation assumptions.')
    age=2026-integer(form['birth_year'],1967,2007);ret=integer(form['retirement_age'],age+1,71)
    # Only currently under 60, no already-received benefits/pension or special histories.
    if not 19<=age<60:raise ValueError('Guided intake supports ages 19–59 in 2026; use a frozen fictional case for other supported histories.')
    for k in MONEY:
        if k=='business':exact(form[k])
        else:dollars(form[k])
    if form['status'] not in ('employee','self_employed','mixed'):raise ValueError('Unsupported employment status.')
    if form['style'] not in ('passive','no_preference'):raise ValueError('Active security selection is not supported.')
    if not isinstance(form['accounts'],list) or not set(form['accounts'])<= {'rrsp','tfsa','taxable','fhsa'} or not form['accounts']:raise ValueError('Choose supported accounts.')
    if len(form['accounts'])!=len(set(form['accounts'])):raise ValueError('Duplicate account permissions.')
    if not isinstance(form['opportunities'],list) or not set(form['opportunities'])<=set(BASE_ASSETS)|{'INV02','INV14'}:raise ValueError('Choose supported core investments only.')
    # Start with the public frozen assumption snapshots, then overwrite every
    # client/history field. No case-specific amounts are inherited.
    q=deepcopy(case_packet('C2-01')['request']);r=q['retirement'];src=r['source'];p=src['client_profile'];a=p['accounts']
    p.update(client_id='fictional_manual',birth_year=form['birth_year'],birth_month=integer(form['birth_month'],2,12),status=form['status'],marital_status='single',dependants=0,employment_income=dollars(form['employment']),business_net_income=str(exact(form['business'])),annual_essential_expenses=dollars(form['essential']),annual_discretionary_expenses=dollars(form['discretionary']),retirement_expenses='0',cash_reserve=dollars(form['reserve']),capital_loss_carryforward=dollars(form['capital_loss']),tuition_carryforward_federal='0',cpp_monthly_at_65=dollars(form['cpp']),oas_residency_years=integer(form['oas_years'],0,age-18),employer_pension_annual='0',fhsa_eligible=False,retirement_age_min=ret,retirement_age_max=ret,equity_min='0',equity_max='1',residence=None,debts=[])
    for k in ('cash','rrsp','tfsa','taxable','taxable_acb','rrsp_room','tfsa_room'):a[k]=dollars(form[k])
    a.update(rrif='0',fhsa='0',fhsa_open_year=None,fhsa_room=None,fhsa_lifetime_contributions=None,fhsa_lifetime_rrsp_transfers=None,fhsa_unused_deductions=None,fhsa_closed=None,fhsa_contributions_blocked=None,fhsa_history_confirmed=None,unused_rrsp_deductions=dollars(form['unused_rrsp']),tfsa_withdrawals_previous_year=dollars(form['tfsa_previous_withdrawals']),rrsp_excess_contributions='0')
    if D(a['taxable'])==0 and D(a['taxable_acb']):raise ValueError('Zero taxable market value requires zero ACB in guided scope.')
    if not isinstance(form['debts'],list) or len(form['debts'])>8:raise ValueError('At most eight ordinary debts.')
    for i,d in enumerate(form['debts']):
        if set(d)!= {'balance','rate','payment'}:raise ValueError('Debt requires balance, annual rate and annual payment.')
        p['debts'].append(dict(id=f'debt_{i+1}',balance=dollars(d['balance']),annual_rate=pct(d['rate']),annual_payment=dollars(d['payment'])))
    # Opening-year 2026 boundary: prior history ends December 2025.
    f=form['fhsa']
    if f is None:
        if 'fhsa' in form['accounts']:raise ValueError('FHSA permission requires eligibility or confirmed ordinary history.')
    else:
        keys={'mode','eligible_to_open','confirmed','open_year','balance','room','contributions','transfers','unused_deductions','closed','blocked'}
        if not isinstance(f,dict) or set(f)!=keys or f['confirmed'] is not True or any(type(f[k]) is not bool for k in ('eligible_to_open','closed','blocked')):raise ValueError('Complete and confirm ordinary FHSA history.')
        if f['mode'] not in ('new','existing'):raise ValueError('Unsupported FHSA history mode.')
        for k in ('balance','room','contributions','transfers','unused_deductions'):dollars(f[k])
        if f['eligible_to_open'] and (form['home'] is not None or age<19):raise ValueError('Guided new FHSA eligibility requires confirmed nonowner.')
        p['fhsa_eligible']=f['eligible_to_open']
        if f['mode']=='new':
            if not f['eligible_to_open'] or f['open_year'] is not None or any(D(f[k]) for k in ('balance','room','contributions','transfers','unused_deductions')) or f['closed'] or f['blocked']:raise ValueError('New FHSA must be eligible with no opening history, assets or room yet.')
        else:
            y=integer(f['open_year'],2023,2025)
            if y-form['birth_year']<19:raise ValueError('FHSA opening age outside guided Ontario scope.')
            if f['closed'] and (D(f['balance']) or D(f['room'])):raise ValueError('Closed FHSA cannot hold funds or room.')
            if f['blocked'] and D(f['room']):raise ValueError('Blocked FHSA cannot have available room.')
            a.update(fhsa=dollars(f['balance']),fhsa_open_year=y,fhsa_room=dollars(f['room']),fhsa_lifetime_contributions=dollars(f['contributions']),fhsa_lifetime_rrsp_transfers=dollars(f['transfers']),fhsa_unused_deductions=dollars(f['unused_deductions']),fhsa_closed=f['closed'],fhsa_contributions_blocked=f['blocked'],fhsa_history_confirmed=True)
        if 'fhsa' in form['accounts'] and (f['closed'] or f['blocked'] or (f['mode']=='existing' and D(f['contributions'])+D(f['transfers'])>=40000)):raise ValueError('FHSA contribution permission requires an available participation path.')
    h=form['home'];m=None
    if h is not None:
        if set(h)!= {'value','mortgage'}:raise ValueError('Residence requires value and mortgage (or null).')
        if h['mortgage'] is not None:
            t=h['mortgage'];expected={'balance','rate','monthly_payment','amortization_months','term_months','renewal_rate','renewal_term_months','annual_extra_limit'}
            if set(t)!=expected:raise ValueError('Complete mortgage contract required.')
            m=dict(id='primary_mortgage',balance=dollars(t['balance']),annual_rate=pct(t['rate']),monthly_payment=dollars(t['monthly_payment']),amortization_months=integer(t['amortization_months'],1,600),term_months=integer(t['term_months'],1,600),renewal_rate=pct(t['renewal_rate']),renewal_term_months=integer(t['renewal_term_months'],1,600),annual_extra_limit=dollars(t['annual_extra_limit']))
        p['residence']=dict(market_value=dollars(h['value']),annual_appreciation='0.021',expenses_include_housing_costs=True,expenses_exclude_debt_payments=True,mortgage=m)
    r.update(retirement_age=ret,wealth_target_real=dollars(form['wealth_target']))
    src['strategy'].update(retirement_age=ret,rrsp_share='0',tfsa_share='0',fhsa_share='0',equity_working='0.4',equity_retired='0.4',cpp_age=65,oas_age=65)
    src['synthetic_investments'].update(opening_equity_value='0',opening_equity_acb='0')
    pref=q['preferences'];pref.update(confirmed=True,risk_tolerance=form['risk'],income_stability=form['stability'],investment_style=form['style'],minimum_reserve_months=integer(form['reserve_months'],0,36),permitted_accounts=form['accounts'],permitted_opportunities=form['opportunities'][:],allow_secured_borrowing=False,secured_credit=None,allow_property=False,property_opportunity=None)
    credit=form['credit'];prop=form['property'];rental=None
    if credit is not None:
        if set(credit)!= {'limit','max_draw','rate','ltv','confirmed'} or credit['confirmed'] is not True or h is None or form['risk']=='conservative' or 'taxable' not in form['accounts']:raise ValueError('Credit requires homeowner, taxable permission, nonconservative profile and explicit fictional lender confirmation.')
        if D(pct(credit['ltv']))>D('.65'):raise ValueError('Combined LTV cannot exceed 65% in this research scope.')
        pref.update(allow_secured_borrowing=True,secured_credit=dict(facility_id='fictional_heloc',approved_limit=dollars(credit['limit']),opening_balance='0',annual_rate=pct(credit['rate']),client_max_new_draw=dollars(credit['max_draw']),collateral_id='primary_residence',collateral_value=p['residence']['market_value'],prior_secured_balance=m['balance'] if m else '0',max_combined_ltv=pct(credit['ltv']),lender_confirmed=True))
    if prop is not None:
        keys={'price','down','closing','reserve','rent','expenses','vacancy','rate','amortization_months','max_mortgage','scope_confirmed'}
        if set(prop)!=keys or prop['scope_confirmed'] is not True:raise ValueError('Confirm restricted Ontario rental property scope.')
        if D(pct(prop['down']))<D('.20') or D(dollars(prop['closing']))<ltt(D(dollars(prop['price']))):raise ValueError('At least 20% down and closing costs inclusive of Ontario LTT required.')
        pref.update(allow_property=True,property_opportunity=dict(opportunity_id='fictional_rental',purchase_price=dollars(prop['price']),minimum_down_payment=pct(prop['down']),closing_costs=dollars(prop['closing']),initial_reserve=dollars(prop['reserve']),annual_gross_rent=dollars(prop['rent']),annual_operating_cost=dollars(prop['expenses']),annual_vacancy=pct(prop['vacancy']),annual_mortgage_rate=pct(prop['rate']),amortization_months=integer(prop['amortization_months'],12,600),maximum_mortgage=dollars(prop['max_mortgage']),financing_status='hypothetical' if exact(prop['max_mortgage']) else 'cash_only'))
        pref['permitted_opportunities']+=['INV12','INV13'];rental=RentalPlan(earliest_year=2026,mortgage_term_years=5,renewal_rate=D(pct(prop['rate'])),appreciation=D('.025'),sale_cost_rate=D('.05'),acknowledge_hypothetical_financing=True,scope_confirmed=True,source='Fictional guided questionnaire; ordinary Ontario resale outside Toronto')
    q=InvestmentRequest.from_json(json.dumps(q));cap=capacity(q);e=eligibility(q)
    safe=[k for k in BASE_ASSETS if k in form['opportunities'] and not REGISTRY[k].equity_like];equity=[k for k in BASE_ASSETS if k in form['opportunities'] and REGISTRY[k].equity_like]
    if not safe:raise ValueError('At least one core non-equity asset required.')
    eq=D(pct(form['baseline_equity']))
    if eq>cap['maximum_equity_like_weight'] or eq>len(equity)*cap['maximum_single_equity_like_weight']:raise ValueError('Baseline equity exceeds current profile limits; lower the allocation or change the permitted universe.')
    # Distribute equity across selected geographic classes; explicit synthetic assumption.
    part=(eq/len(equity)).quantize(D('.0001'),rounding=ROUND_DOWN) if equity else Z
    eq_weights=({k:part for k in equity[:-1]}|{equity[-1]:eq-part*(len(equity)-1)}) if equity else {}
    w={k:v for k,v in eq_weights.items() if v};w[safe[-1]]=1-sum(w.values(),Z)
    if any(v>cap['maximum_single_equity_like_weight'] for k,v in w.items() if REGISTRY[k].equity_like):raise ValueError('Rounded baseline equity exceeds concentration limit.')
    vals=split(D(a['taxable']),w);basis=split(D(a['taxable_acb']),w);o={k:Position(vals[k],basis[k]) for k in w};rg={k:w for k in ('rrsp','tfsa','fhsa','rrif')}
    shares={k:D(pct(form['baseline_'+k])) for k in ('rrsp','tfsa','fhsa','taxable','debt')}
    if sum(shares.values(),Z)>1:raise ValueError('Baseline surplus shares exceed 100%.')
    if any(shares[k] and k not in form['accounts'] for k in ('rrsp','tfsa','fhsa','taxable')):raise ValueError('Baseline contribution to excluded account.')
    if shares['debt'] and e['opportunities']['INV14']['status']!='conditional':raise ValueError('Baseline debt share requires eligible debt.')
    b=ReadinessPlan(annual=Shares(**shares,cash=1-sum(shares.values(),Z)),gic_terms=GICTerms(term_years=3,annual_rate=D('.0252'),source='Synthetic quote; replaced by stochastic quotes'))
    pilot=b.model_copy(update={'financing':FinancingPolicy(rental=rental)})
    s=PilotAssumptions.from_json(json.dumps(case_packet('C2-03' if form['status']!='employee' else 'C2-01')['assumptions']))
    return json_safe(dict(schema=SCHEMA,case='custom',origin='guided_fictional',request=q.model_dump(mode='json'),opening={k:asdict(v) for k,v in o.items()},target=w,registered=rg,baseline=b.model_dump(mode='json'),pilot=pilot.model_dump(mode='json'),assumptions=s.model_dump(mode='json')))

def decode(packet,*,check_baseline=False):
    if not isinstance(packet,dict) or set(packet)!= {'schema','case','origin','request','opening','target','registered','baseline','pilot','assumptions'} or packet['schema']!=SCHEMA:raise ValueError('Unsupported CFAI profile envelope.')
    if packet['origin']=='frozen_case':
        if packet!=case_packet(packet['case']):raise ValueError('Frozen fictional case changed; use guided intake for custom profiles.')
    elif packet['origin']!='guided_fictional' or packet['case']!='custom':raise ValueError('Unsupported profile origin.')
    q=InvestmentRequest.from_json(json.dumps(packet['request']));o={k:Position(D(v['value']),D(v['acb'])) for k,v in packet['opening'].items()};w={k:D(v) for k,v in packet['target'].items()};rg={k:{a:D(v) for a,v in x.items()} for k,x in packet['registered'].items()};b=ReadinessPlan.from_json(json.dumps(packet['baseline']));p=ReadinessPlan.from_json(json.dumps(packet['pilot']));s=PilotAssumptions.from_json(json.dumps(packet['assumptions']))
    if packet['origin']=='guided_fictional':
        # Custom import must be round-tripped from the guided questionnaire,
        # not an arbitrary edited financial-engine request. Enforced at API boundary.
        if q.retirement.source.client_profile.client_id!='fictional_manual':raise ValueError('Fictional profile ID required.')
    pre=preflight(q)
    if not pre['ready_for_core_search']:raise ValueError('; '.join(pre['reasons']))
    validate_plan(q,b);validate_plan(q,p)
    if check_baseline:
        with accelerated():evaluate(q,o,w,rg,b,cost_bps=10,include_risk=False,compact=True)
    return q,o,w,rg,b,p,s

def preview(packet,*,check_baseline=True):
    q,*_=decode(packet,check_baseline=check_baseline);p=q.retirement.source.client_profile;a=p.accounts
    assets=sum((getattr(a,k) for k in ('cash','rrsp','tfsa','rrif','fhsa','taxable')),Z)+(p.residence.market_value if p.residence else Z)
    liabilities=sum((d.balance for d in p.debts),Z)+(p.residence.mortgage.balance if p.residence and p.residence.mortgage else Z)
    return json_safe(dict(case=packet['case'],age=2026-p.birth_year,retirement_age=q.retirement.retirement_age,years=q.retirement.years,assets=assets,liabilities=liabilities,net_worth=assets-liabilities,capacity=capacity(q),eligibility=eligibility(q),profile_digest=_hash(packet),profile=p.model_dump(mode='json'),preferences=q.preferences.model_dump(mode='json'),baseline=packet['baseline'],baseline_target=packet['target'],registered_targets=packet['registered'],uncertainty=packet['assumptions'],scope='fictional 2026 Ontario planning; deterministic preflight only'))

# Import/export uses original guided form, not arbitrary engine envelopes.
def resolve(selection):
    if not isinstance(selection,dict):raise ValueError('Profile selection required.')
    if set(selection)=={'case'}:return case_packet(selection['case'])
    if set(selection)=={'form'}:return manual_packet(selection['form'])
    raise ValueError('Choose a frozen case or a guided questionnaire.')
