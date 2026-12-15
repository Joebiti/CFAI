"""E.1 presentation-specific regressions; all archived financial results remain immutable."""
import json,threading,urllib.request,urllib.error,hashlib,zipfile
from pathlib import Path
from decimal import Decimal as D
import pytest
ROOT=Path(__file__).resolve().parents[2]
from release_d.visual_data import distribution,archived_visuals
from release_d.server import Server,Jobs,public_report,final_evidence
from release_d.storage import unpack
from release_d.plan_export import render


def test_percentiles_and_incomplete_paths():
    r={'expected_paths':4,'unsupported_paths':0,'outcomes':[{'status':'valid','wealth':v} for v in ['30','-10','10','20']]}
    assert distribution(r)=={'count':4,'p05':'-7.00','p25':'5.00','p50':'15.0','p75':'22.50','p95':'28.50'}
    r['unsupported_paths']=1;assert distribution(r) is None
    r['unsupported_paths']=0;r['outcomes'].pop();assert distribution(r) is None






def test_report_provenance_and_unavailable_annual_amounts():
    e=final_evidence()['evidence'];c=e['cases'][0];p=c['policies'][1]
    text=render(p,case=c['case'],scope=e['scope'],method=e['method'])
    assert 'Your financial action plan' in text and 'Hybrid NSGA-II' in text and 'cover-metric' in text and p['key'] in text
    assert 'Independent financial outcomes' in text and 'Tax consequences' in text and 'Risk and limitations' in text
    if not p['action_plan']['annual']:assert 'Unavailable' in text and p['action_plan']['example_unavailable'] in text


def test_new_http_routes_and_automatic_optimizer(tmp_path):
    jobs=Jobs(tmp_path/'jobs');s=Server(('127.0.0.1',0),jobs);t=threading.Thread(target=s.serve_forever,daemon=True);t.start()
    def call(path,body=None,auth=True):
        h={'Origin':s.origin}
        if auth:h['X-CFAI-Token']=s.token
        if body is not None:h['Content-Type']='application/json'
        with urllib.request.urlopen(urllib.request.Request(s.origin+path,headers=h,data=None if body is None else json.dumps(body).encode()),timeout=20) as r:return r.read(),r.headers
    try:
        html,headers=call('/');assert b'id="method"' not in html and b'/e1.js' in html and b'id="homeCases"' in html
        assert "script-src 'self'" in headers['Content-Security-Policy'];assert b'archived' in call('/e1.js')[0]
        with pytest.raises(urllib.error.HTTPError) as exc:call('/api/visual-evidence',auth=False)
        assert exc.value.code==403
        v=json.loads(call('/api/visual-evidence')[0]);assert len(v['comparison'])==24
        with pytest.raises(urllib.error.HTTPError) as exc:call('/api/jobs',dict(selection={'case':'C2-05'},mode='preview',method='random',fictional=True))
        assert exc.value.code==400 and b'automatically' in exc.value.read() and not jobs.list()
    finally:jobs.shutdown();s.shutdown();s.server_close();t.join()


