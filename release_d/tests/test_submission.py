from release_d.server import final_evidence
from release_d.intake import CASES, case_packet, preview
from release_d.visual_data import archived_visuals
from release_d.jobs import build_contract


def test_frozen_submission_data():
    e = final_evidence()['evidence']
    v = archived_visuals()
    assert len(e['cases']) == len(v['frontiers']) == len(v['targets']) == 6
    assert sum(len(c['policies']) for c in e['cases']) == 23
    assert sum(len(p['example_path']) for c in e['cases'] for p in c['policies']) == 469
    assert len(v['comparison']) == 24
    for c in e['cases']:
        assert set(v['distributions'][c['case']]) == {p['key'] for p in c['policies']}


def test_all_live_case_contracts():
    for case in CASES:
        assert preview(case_packet(case))['years'] > 0
        for mode in ('preview', 'expanded_preview'):
            assert build_contract({'case': case}, mode, 'hybrid')['selection']['case'] == case
