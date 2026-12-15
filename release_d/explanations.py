"""Bounded local Ollama statement selector; never accepts generated financial facts."""
from decimal import Decimal as D
from runtime.application.personal_planning.explain import choose

def money(v):return f'CAD {D(str(v)):,.2f}' if v is not None else 'unavailable'
def pct(v):return f'{D(str(v))*100:.2f}%' if v is not None else 'unavailable'
def facts(report,index):
    if type(index)!=int or not 0<=index<len(report['final']):raise ValueError('Unknown policy index.')
    x=report['final'][index];h=x['holdout'];scope='Interactive fictional research only, not advice or final academic validation.'
    if h['unsupported_paths']:return {'coverage':f'{h["unsupported_paths"]} of {h["expected_paths"]} paths unsupported; no complete objective estimate. '+scope}
    fs={'wealth':f'Mean real after-tax retirement wealth is {money(h["mean_wealth"])}; worst-5% mean wealth is {money(h["lower_tail_wealth"])}. These are conditional model estimates.', 'tax':f'Mean discounted incurred income tax is {money(h["mean_tax_pv"])}; the terminal valuation tax is distinct.', 'financing':f'Property was acquired on {pct(h["property_acquisition_rate"])} of paths and secured credit was used on {pct(h["credit_draw_rate"])}. Neither is guaranteed.', 'risk':f'Funding success is {pct(h["financial_success_rate"])}; complete policy success is {pct(h["policy_success_rate"])}. These measures differ.'}
    if index:fs['paired']=f'Paired mean wealth difference from baseline is {money(x["paired_baseline_comparison"].get("mean_wealth_delta"))}; not proof of superiority.'
    fs['coverage']=f'{h["confirmed_successes"]}/{h["expected_paths"]} successful paths; simultaneous exact lower confidence bound {pct(x["simultaneous_exact_lower_95"])} versus required {pct(h["minimum_success"])}. '+('Interactive model gate met. ' if x['holdout_threshold_met'] else 'Required model gate not established. ')+scope
    return fs

def explain(report,index,use_model=False):
    if type(use_model)!=bool:raise ValueError('Explicit explanation mode required.')
    fs=facts(report,index)
    # Inherited choose() only returns approved sentence IDs and enforces coverage.
    return choose(fs,use_model=use_model)
