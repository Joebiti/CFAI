"""Monthly proxy calibration sensitivity, not a validated annual macro model.
Recolor the original eleven standardized financial innovations, retain the original macro innovations. Their resulting cross-dependence is constructed,
not estimated from monthly macro data. Preserve the original forward anchors.
"""
from dataclasses import replace
import json,math,hashlib
import numpy as np
from cfai.economics import ASSETS,AssetReturns
from cfai.scenarios import RiskSpec,calibrate
from .scenarios_b1 import ROOT,RISK_FILE,BASE_ASSETS,EXTRA,REGISTRY,dec,log_sd
from .scenarios_c1 import bank_for as prior_bank

def bank_for(q,spec,*,seed,paths,label,model='baseline'):
    if model!='monthly_proxy_sensitivity':return prior_bank(q,spec,seed=seed,paths=paths,label=label,model=model)
    bank=prior_bank(q,spec,seed=seed,paths=paths,label=label,model='baseline')
    file=ROOT/'release_c3_evidence/monthly_calibration.json';raw=json.loads(file.read_text())['monthly_log'];ids=raw['columns'];corr=np.array(raw['correlation']);new_sd=np.array(raw['sample_sd'])*math.sqrt(12);newL=np.linalg.cholesky(corr)
    original=json.loads((ROOT/'release_b1_evidence/source_audit.json').read_text())['joint_annual'];order=[next(k for k in BASE_ASSETS if REGISTRY[k].factor==f) for f in ASSETS]+['inflation']+list(EXTRA)+['HPI_ONTARIO','prime_innovation'];idx=[original['columns'].index(k) for k in order];old=np.asarray(original['correlation'])[np.ix_(idx,idx)];base=calibrate(q.retirement.source.economic_path.assumptions,RiskSpec.from_mapping(json.loads(RISK_FILE.read_text())));T=np.eye(len(order));T[:7,:7]=np.linalg.cholesky(np.array(base.log_correlation))@np.linalg.inv(np.linalg.cholesky(old[:7,:7]));old=T@old@T.T;ii=[order.index(k) for k in ids];oldL=np.linalg.cholesky(old[np.ix_(ii,ii)]);transform=newL@np.linalg.inv(oldL)
    old_sd=dict(zip(order[:7],base.log_sigmas));old_mean=dict(zip(order[:7],base.log_means));observed=dict(zip(original['columns'],original['sample_sd']));anchors=bank.manifest['forward_anchors'];
    for k in EXTRA:
        old_sd[k]=log_sd(float(anchors[k]),observed[k]);old_mean[k]=math.log1p(float(anchors[k]))
    if any(old_sd[k]<=0 for k in ids):raise ValueError('zero volatility cannot recolor')
    result=[]
    for p in bank.paths:
        econ=[];years=[]
        for e,y in zip(p.path.years,p.years):
            original_returns={k:getattr(e.returns,REGISTRY[k].factor) for k in BASE_ASSETS}|dict(y.extra_returns)
            innovations=np.array([(math.log1p(float(original_returns[k]))-old_mean[k])/old_sd[k] for k in ids]);z=transform@innovations
            new={k:dec(math.expm1(old_mean[k]+new_sd[i]*z[i])) for i,k in enumerate(ids)}
            returns=AssetReturns(*[new.get(k,original_returns[k]) for k in order[:6]])
            econ.append(replace(e,returns=returns));years.append(replace(y,extra_returns=tuple((k,new[k]) for k in EXTRA)))
        result.append(replace(p,path=replace(p.path,years=tuple(econ),label=p.path.label+':monthly_proxy'),years=tuple(years)))
    return replace(bank,paths=tuple(result),manifest={**bank.manifest,'calibration_status':'research_sensitivity_only','c3_monthly_proxy_sha256':hashlib.sha256(file.read_bytes()).hexdigest(),'c3_model':'monthly log proxy shrinkage, iid annualization sqrt(12); recolored financial innovations; macro path retained; cash proxy annualization assumes independent innovations and does not model yield persistence; resulting financial/macro dependence constructed, not jointly estimated; original forward anchors preserved'})
