"""Shared live application helpers, extracted from the original release scripts."""
import hashlib, json, platform, sys
from pathlib import Path
from decimal import Decimal as D
from importlib.metadata import version
ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / 'runtime/financial_engine/core'))
from cfai.projection import _canonical, _hash, _unique, _constant
from cfai2.preferences import InvestmentRequest
from cfai2.release_a import Position, Z, ForwardAsset, DistributionRates
from cfai2.registered_gic_b1 import ReadinessPlan
from cfai2.scenarios_b1 import PilotAssumptions
from cfai2.search_c import Settings, PolicyCandidate
from cfai2.paths_c3 import OutcomeC1
E = ROOT / 'release_b1_examples'
FROZEN_SOURCE = '5d0c3aa34c729981f248df82890af21139a8ae051ef46cae4c2a55b525497a44'

def source_fingerprint():
    """Fingerprint the actual packaged live engine, helpers and model inputs."""
    roots = [ROOT/'runtime/financial_engine/core', ROOT/'runtime/examples', E]
    roots += [ROOT/x for x in ('phase4_evidence','phase4b_evidence','release_b1_evidence','release_c2_evidence','release_c3_evidence','release_c_evidence')]
    paths = [p for r in roots for p in r.rglob('*') if p.is_file() and '__pycache__' not in p.parts and p.suffix != '.pyc']
    paths.append(Path(__file__))
    return _hash({p.relative_to(ROOT).as_posix():hashlib.sha256(p.read_bytes()).hexdigest() for p in paths})

def load(row):
    def get(k):
        f=row['files'][k];data=(E/f['path']).read_bytes();assert hashlib.sha256(data).hexdigest()==f['sha256'];return data
    q=InvestmentRequest.from_json(get('request'));a=json.loads(get('allocation'));o={k:Position(D(v['value']),D(v['acb'])) for k,v in a['opening_taxable'].items()};w={k:D(v) for k,v in a['taxable_target'].items()};r={k:{i:D(v) for i,v in m.items()} for k,m in a['registered_targets'].items()};return q,o,w,r,ReadinessPlan.from_json(get('baseline')),ReadinessPlan.from_json(get('pilot')),PilotAssumptions.from_json(get('assumptions'))
DECIMALS={'wealth','taxes','credit_draw','max_financial_equity_weight','max_single_equity_weight','unmet_expenses','debt_shortfall','reserve_shortfall','max_property_share','max_combined_ltv','rrif_shortfall','transaction_costs_nominal','terminal_transaction_costs_nominal'}

def parse(path):return json.loads(path.read_text(encoding='utf-8'),object_pairs_hook=_unique,parse_constant=_constant)

def environment():return dict(python=platform.python_version(),packages={k:version(k) for k in ('numpy','scipy','pydantic','scikit-learn')})

def case_row(case):return next(x for x in parse(E/'cases.json') if x['case']==case)

def restore_policy(item):
    p=item['policy'];c=PolicyCandidate({k:D(v) for k,v in p['target'].items()},{a:{k:D(v) for k,v in w.items()} for a,w in p['registered'].items()},ReadinessPlan.model_validate_json(json.dumps(p['plan'])))
    if c.key!=item['key']:raise ValueError('policy fingerprint mismatch')
    return c

def rows_from(raw):return [OutcomeC1(**{k:D(str(v)) if k in DECIMALS and v is not None else v for k,v in x.items()}) for x in raw]
TICKERS={'INV03':'XGB','INV04':'XCB','INV09':'XDV','INV10':'XQQ','INV11':'XRE'}

def extra_assumptions(q,anchors):
    nav=json.loads((ROOT/'release_c_evidence/etf_nav_2025.json').read_text());dist=json.loads((ROOT/'phase4b_evidence/etf_distributions_2025.json').read_text())['rows'];out={}
    for k,t in TICKERS.items():
        row=dist[t];v={i:D(x) for i,x in row.items()};price=D(nav[k]['nav'])
        # Frozen illustrative 2025 net-cash composition: signed withholding is
        # netted from foreign distribution, no FTC; NOT a legal foreign-tax model.
        amounts=dict(interest=v['other_income'],eligible_dividends=v['eligible_dividends'],noneligible_dividends=v['noneligible_dividends'],foreign_income=v['foreign_income']+v['foreign_tax_paid_signed'],capital_gain_distributions=v['capital_gains'],return_of_capital=v['return_of_capital'])
        if sum(amounts.values(),Z)!=v['total']:raise ArithmeticError('distribution composition mismatch')
        # Exact conservative finite Decimal rate, independent of future realized prices.
        rates={j:(x/price).quantize(D('.00000001')) for j,x in amounts.items()};rates['reinvested']=min(sum(rates.values(),Z),(v['reinvested']/price).quantize(D('.00000001')))
        out[k]=ForwardAsset(geometric_return=anchors[k],distributions=DistributionRates(**rates),assumption_rationale='Research-only: 2025 per-unit net distribution composition divided by Dec 31 2025 NAV; constant sensitivity, not actual future tax or yield; foreign withholding netted in synthetic proxy, no FTC')
    return out
