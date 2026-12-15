"""Storage synchronization regression; native mutex tests run on Windows."""
import errno, os, subprocess, sys, threading, time, concurrent.futures
from pathlib import Path
import pytest
ROOT=Path(__file__).resolve().parents[2];sys.path.insert(0,str(ROOT))
from release_d import storage

@pytest.mark.parametrize('windows',[False,True])
def test_crt_permission_classification(monkeypatch,windows):
    monkeypatch.setattr(storage,'WINDOWS',windows)
    assert storage.sharing_error(PermissionError(errno.EACCES,'denied')) is windows
    assert not storage.sharing_error(PermissionError(errno.EPERM,'unrelated'))
    assert not storage.sharing_error(PermissionError('unrelated'))

def test_storage_io_not_overlapping(tmp_path,monkeypatch):
    p=tmp_path/'progress.json';storage.pack(p,{'n':0});active=0;guard=threading.Lock();read=Path.read_text;replace=storage.os.replace
    def monitored(fn,*args,**kwargs):
        nonlocal active
        with guard:
            assert active==0,'read and replacement overlap'
            active+=1
        try:
            time.sleep(.001)
            return fn(*args,**kwargs)
        finally:
            with guard:active-=1
    def reading(self,*a,**kw):return monitored(read,self,*a,**kw) if self==p else read(self,*a,**kw)
    def replacing(a,b):return monitored(replace,a,b) if b==p else replace(a,b)
    monkeypatch.setattr(Path,'read_text',reading);monkeypatch.setattr(storage.os,'replace',replacing)
    def reader():
        prev=0
        for _ in range(45):
            n=storage.unpack(p)['n'];assert n>=prev;prev=n
    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
        fs=[pool.submit(reader) for _ in range(3)]
        for i in range(1,41):storage.pack(p,{'n':i})
        for f in fs:f.result(timeout=30)
    assert storage.unpack(p)=={'n':40};assert list(tmp_path.iterdir())==[p]

def test_cross_process_progress(tmp_path):
    p=tmp_path/'progress.json';storage.pack(p,{'n':0})
    code='''from release_d.storage import pack\nfrom pathlib import Path\nimport sys,time\np=Path(sys.argv[1])\nfor i in range(1,81):\n pack(p,{'n':i});time.sleep(.003)\n'''
    env={**os.environ,'OPENBLAS_NUM_THREADS':'1','OMP_NUM_THREADS':'1'}
    proc=subprocess.Popen([sys.executable,'-c',code,str(p)],cwd=ROOT,env=env)
    try:
        def read():
            old=0;deadline=time.monotonic()+45
            while time.monotonic()<deadline:
                n=storage.unpack(p)['n'];assert n>=old;old=n
                if n==80:return
                assert proc.poll() in (None,0);time.sleep(.002)
            pytest.fail('writer did not complete')
        with concurrent.futures.ThreadPoolExecutor(max_workers=3) as pool:
            for f in [pool.submit(read) for _ in range(3)]:f.result(timeout=50)
        assert proc.wait(timeout=10)==0;assert storage.unpack(p)=={'n':80}
    finally:
        if proc.poll() is None:proc.kill();proc.wait(timeout=10)

@pytest.mark.skipif(os.name!='nt',reason='native Windows abandoned mutex recovery')
def test_abandoned_mutex_recovery(tmp_path):
    p=tmp_path/'progress.json';storage.pack(p,{'n':1})
    # Parent holds a handle so the native mutex survives the child termination.
    import hashlib
    key=hashlib.sha256(os.path.normcase(str(p.resolve())).encode("utf-8")).hexdigest()
    handle=storage._kernel.CreateMutexW(None,False,"Local\\CFAI2_storage_"+key)
    assert handle
    code='''from release_d.storage import destination_lock\nimport sys,os\nwith destination_lock(sys.argv[1]):\n print('locked',flush=True);os._exit(7)\n'''
    try:
        r=subprocess.run([sys.executable,'-c',code,str(p)],cwd=ROOT,capture_output=True,timeout=30)
        assert r.returncode==7 and b'locked' in r.stdout
        assert storage.unpack(p)=={'n':1};storage.pack(p,{'n':2});assert storage.unpack(p)=={'n':2}
    finally:storage._kernel.CloseHandle(handle)

def test_packaged_final_evidence_and_exports(tmp_path):
    import json, urllib.request
    from release_d.server import Server, Jobs
    jobs=Jobs(tmp_path/'jobs');server=Server(('127.0.0.1',0),jobs)
    thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
    def get(path):
        with urllib.request.urlopen(urllib.request.Request(server.origin+path,headers={'X-CFAI-Token':server.token}),timeout=15) as r:return r.read()
    try:
        r=json.loads(get('/api/final-evidence'));assert r['status']=='audited_final_research';e=r['evidence']
        assert e['independent_projections']==94208 and not e['smoke'] and len(e['cases'])==6
        assert sum(p['gate'] for c in e['cases'] for p in c['policies'][1:])==15
        assert sum(len(c['policies']) for c in e['cases'])==23
        for c in e['cases']:
            for i,p in enumerate(c['policies']):
                assert p['paths']==4096 and not p['unsupported']
                assert b'Tax consequences' in get(f'/api/final-evidence/{c["case"]}/plan/{i}')
        assert b'objective_labels' in get('/api/final-evidence/csv')
    finally:server.shutdown();server.server_close();thread.join();jobs.shutdown()
