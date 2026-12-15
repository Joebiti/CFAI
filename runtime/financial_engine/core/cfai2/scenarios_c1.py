"""Alternative constructed dependence sensitivity. Not fitted recession hazard.
Baseline uses exactly the old generator; adverse version adds conditional events
on a low Canadian-equity year, with independent per-path/year random uniforms.
Neither is validated as a forecast. Never mix banks across methods.
"""
from dataclasses import replace
from decimal import Decimal as D
from hashlib import sha256
from random import Random
from .scenarios_b1 import build_bank
from .release_a import ONE,Z

def bank_for(q,spec,*,seed,paths,label,model='baseline'):
    bank=build_bank(q,spec,seed=seed,paths=paths,label=label)
    if model=='baseline':return bank
    if model!='recession_sensitivity':raise ValueError('unknown bank model')
    out=[]
    for p in bank.paths:
        ys=[]
        for y in p.years:
            if p.path.at(y.year).returns.canadian_equity<=D('-.15'):
                rng=Random(int.from_bytes(sha256(f'c1:{seed}:{label}:{p.id}:{y.year}'.encode()).digest()[:16],'big'))
                income=min(y.income_fraction,spec.income_fraction_if_event) if rng.random()<.20 else y.income_fraction
                vacancy=min(ONE,y.vacancy_delta+D('.10')) if rng.random()<.25 else y.vacancy_delta
                y=replace(y,income_fraction=income,vacancy_delta=vacancy)
            ys.append(y)
        out.append(replace(p,years=tuple(ys)))
    return replace(bank,paths=tuple(out),manifest={**bank.manifest,'c1_dependence':'constructed sensitivity: extra 20% disruption and 25% vacancy increment conditional on Canadian equity return <= -15%; not fitted probabilities','calibration_status':'research_sensitivity_only'})
