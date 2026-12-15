"""E.2 data reconciliation, provenance, exports and HTTP regressions."""
from pathlib import Path
from decimal import Decimal as D
import csv,io,json,zipfile,threading,urllib.request,urllib.error
import pytest
from release_d.storage import unpack
from release_d.e2_data import histogram,annual_csv,research
from release_d.visual_data import archived_visuals
from release_d.server import Server,Jobs,final_evidence
from release_d.plan_export import render
ROOT=Path(__file__).resolve().parents[2]
@pytest.fixture(scope='module')
def final():return unpack(ROOT/'data/final.json')


def test_annual_ledger_reconciliation(final):
    for c in final['cases']:
        for p in c['policies']:
            assert len(p['example_path'])==c['profile']['years']
            for y in p['example_path']:
                a=y['capital'];assert D(y['cash_error'])==D(y['wealth_error'])==0
                assert sum(D(a[k]) for k in ('liquid_purchase','gic_purchase','extra_debt_paid','property_deposit','retained_unallocated'))==D(a['residual_budget'])
                assert sum(D(v['value']) for v in y['taxable'].values())+D(y['gic_locked'])==D(y['taxable_total']['value'])
                for k,r in y['registered_asset_accounting'].items():assert sum(D(v) for v in r['closing_policy_allocation'].values())==D(y['registered'][k])

def test_historical_histograms_and_targets(final):
    v=archived_visuals();assert len(v['targets'])==6
    for c in final['cases']:
        for p in c['policies']:
            h=v['histograms'][c['case']][p['key']];assert sum(h['counts'])==h['count']==4096;assert len(h['edges'])==25
            assert v['distributions'][c['case']][p['key']]['count']==4096
    assert histogram({'expected_paths':1,'unsupported_paths':1,'outcomes':[{'status':'unsupported'}]}) is None
    h=histogram({'expected_paths':2,'unsupported_paths':0,'outcomes':[{'status':'valid','wealth':'-20'},{'status':'valid','wealth':'-20'}]});assert sum(h['counts'])==2

def test_exports_every_case(final):
    for c in final['cases']:
        for p in c['policies']:
            rows=list(csv.DictReader(io.StringIO(annual_csv(p).decode('utf-8-sig'))));assert len(rows)==c['profile']['years']
            assert rows[0]['nominal_market_net_worth']==p['example_path'][0]['market_net_worth_nominal']
            assert rows[-1]['year']==str(2026+c['profile']['years']-1)
            text=render(p,case=c['case'],scope=final['scope'],method=final['method']);assert 'Verified annual financial trajectory' in text and 'Annual account composition' in text and p['key'] in text
            assert 'not an expected annual forecast' in text

def test_case_policy_identity_and_diagnostics(final):
    pairs=[(c['case'],p['key']) for c in final['cases'] for p in c['policies']];assert len(set(pairs))==23
    assert len({k for _,k in pairs})<23
    assert not any(p['gate'] for c in final['cases'] if c['case']=='C2-04' for p in c['policies'])
    assert sum(p['gate'] for c in final['cases'] for p in c['policies'][1:])==15

def test_curated_research():
    r=research();assert {'core','monthly','ml'}==set(r);assert set(r['ml'])=={'direct','multifidelity','transfer'};assert all(len(v)>100 for v in r['ml'].values())

def test_authenticated_e2_endpoints(tmp_path):
    jobs=Jobs(tmp_path/'jobs');s=Server(('127.0.0.1',0),jobs);t=threading.Thread(target=s.serve_forever,daemon=True);t.start()
    def call(path,auth=True):
        h={'Origin':s.origin};h.update({'X-CFAI-Token':s.token} if auth else {})
        with urllib.request.urlopen(urllib.request.Request(s.origin+path,headers=h),timeout=30) as r:return r.read()
    try:
        assert b'/e2.js' in call('/');assert b'function e2Get' in call('/e2.js')
        for path in ('/api/research-methodology','/api/final-evidence/C2-06/annual/3'):
            with pytest.raises(urllib.error.HTTPError) as err:call(path,False)
            assert err.value.code==403
            assert call(path)
        rows=list(csv.DictReader(io.StringIO(call('/api/final-evidence/C2-06/annual/3').decode('utf-8-sig'))));assert len(rows)==25
        with pytest.raises(urllib.error.HTTPError):call('/api/final-evidence/C2-04/annual/3')
    finally:jobs.shutdown();s.shutdown();s.server_close();t.join()
