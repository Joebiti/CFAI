"""D32/D33: preserve original source-linked baseline. Expanded common annual
matrix uses 14 full years with standardized shrinkage and explicit opt-in.
Monthly NAV data independently characterize proxy risk; not forward forecasts.
"""
from .release_a import *
from .release_a import calibration as previous_calibration


def calibration(q,plan):
    if not plan.extra_assets:return previous_calibration(q,plan)
    raw=json.loads((ROOT/'release_b1_evidence/source_audit.json').read_text())['joint_annual']
    ids=tuple(BASE_ASSETS)+tuple(k for k in EXTRA if k in plan.extra_assets)
    index=[raw['columns'].index(k) for k in ids];corr=np.array(raw['correlation'])[np.ix_(index,index)];np.fill_diagonal(corr,1.)
    sd=np.array(raw['sample_sd'])[index];base={v.opportunity_id:v for v in previous_calibration(q,plan.model_copy(update={'extra_assets':{}})).assets};rows=[]
    for k,v in zip(ids,sd):
        if k in base:rows.append(base[k].model_copy(update={'volatility':float(v),'source':base[k].source+'; 2012-2025 aligned annual sensitivity'}))
        else:
            a=plan.extra_assets[k];rows.append(AssetCalibration(opportunity_id=k,geometric_return=float(a.geometric_return),volatility=float(v),distribution_yield=float(a.distributions.yield_total),source=a.assumption_rationale,source_date='explicit forward assumption; observed risk 2012-2025'))
    return Calibration(status='provisional',correlation_source='B.1 aligned annual 2012-2025; standardized Ledoit-Wolf; research-only',assets=tuple(rows),correlation=tuple(tuple(float(x) for x in row) for row in corr))


def forward_anchor(q):
    """Research proposals; not automatically enabled and not fitted to NAV history.
    RBC Sep 30 2026 page 10 20-year relative bond return differences. Global
    developed REIT from Sun Life is not Canadian XRE; anchor to Canada equity,
    use published global REIT as separate sensitivity only.
    """
    a=q.retirement.source.economic_path.assumptions.returns
    return {'INV03':a.fixed_income-D('.001'),'INV04':a.fixed_income+D('.003'),'INV09':a.canadian_equity,'INV10':a.us_equity,'INV11':a.canadian_equity}
