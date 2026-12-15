"""Loopback-only stdlib HTTP application. No uploaded PDFs, external APIs or telemetry."""
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit
import argparse,json,os,re,secrets,subprocess,sys,threading,webbrowser,csv,io,time
from .intake import ROOT,DEFAULTS,CASES,case_row,resolve,preview,json_safe,stage_slip,REGISTRY
from .jobs import build_contract,MODES,METHODS,SCOPE,app_fingerprint
from .explanations import explain
from .action_plans import markdown,USES
from .plan_export import render as render_plan
from app_support import FROZEN_SOURCE
from .storage import pack,unpack,remove,retry
from .visual_data import archived_visuals, distribution
from cfai.projection import _unique,_constant

STATIC=Path(__file__).parent/'static'
LIMIT=512*1024
PARSER_URL='https://colab.research.google.com/drive/1L4mLAB_Jnk_QP_Nw9BbT-k--bchqvsWB?usp=sharing'
ID=re.compile(r'[a-f0-9]{32}\Z')
class Jobs:
    def __init__(self,root):
        self.root=Path(root).resolve();self.root.mkdir(parents=True,exist_ok=True);self.lock=threading.RLock();self.process=None;self.active=None
    def folder(self,i):
        if not isinstance(i,str) or not ID.fullmatch(i):raise ValueError('Invalid job ID.')
        p=self.root/i
        if not p.is_dir() or p.is_symlink() or not (p/'input.json').is_file():raise ValueError('Unknown job.')
        return p
    def refresh(self):
        if self.process is not None and self.process.poll() is not None:
            p=self.root/self.active
            if not (p/'report.json').exists() and not (p/'error.json').exists():pack(p/'error.json',dict(kind='WorkerExit',message=f'Worker exited with code {self.process.returncode}; resume to retry.'))
            self.process=None;self.active=None
    def start(self,selection,mode,method):
        with self.lock:
            self.refresh()
            if self.process is not None:raise ValueError('One job at a time. Cancel or finish the active job.')
            c=build_contract(selection,mode,method);i=secrets.token_hex(16);p=self.root/i;p.mkdir();pack(p/'input.json',c);self.launch(i,p);return i
    def launch(self,i,p):
        # No shell, inherited client arguments or arbitrary path supplied over HTTP.
        remove(p/'error.json');remove(p/'cancelled.json');remove(p/'progress.json')
        # A terminated process may leave a uniquely named incomplete temp file.
        for temp in p.glob('.*.tmp'):remove(temp)
        env=os.environ.copy();env.update(OPENBLAS_NUM_THREADS='1',MKL_NUM_THREADS='1',OMP_NUM_THREADS='1',PYTHONUNBUFFERED='1')
        with (p/'worker.log').open('ab') as log:
            self.process=subprocess.Popen([sys.executable,'-m','release_d.jobs',str(p)],cwd=ROOT,env=env,stdout=log,stderr=subprocess.STDOUT)
        self.active=i
    def resume(self,i):
        with self.lock:
            self.refresh();p=self.folder(i)
            if self.process is not None:raise ValueError('Another job is active.')
            if (p/'report.json').exists():raise ValueError('Completed job cannot be rerun.')
            c=unpack(p/'input.json')
            if c!=build_contract(c['selection'],c['mode'],c['method']):raise ValueError('Source, environment or input changed; create new job.')
            self.launch(i,p)
    def cancel(self,i):
        with self.lock:
            self.refresh();p=self.folder(i)
            if self.active!=i or self.process is None:raise ValueError('Job is not running.')
            self.process.terminate()
            try:self.process.wait(timeout=5)
            except subprocess.TimeoutExpired:self.process.kill();self.process.wait(timeout=5)
            if not (p/'report.json').exists():pack(p/'cancelled.json',dict(message='Cancelled; completed generation and holdout checkpoints retained.'))
            self.process=None;self.active=None
    def status(self,i):
        with self.lock:
            self.refresh();p=self.folder(i);c=unpack(p/'input.json');out=dict(id=i,case=c['selection'].get('case','custom'),mode=c['mode'],method=c['method'],created=(p/'input.json').stat().st_mtime,state='interrupted')
            if self.active==i:out['state']='running'
            elif (p/'report.json').exists():out['state']='complete'
            elif (p/'cancelled.json').exists():out['state']='cancelled'
            elif (p/'error.json').exists():out.update(state='failed',error=unpack(p/'error.json'))
            if (p/'progress.json').exists():out['progress']=unpack(p/'progress.json')
            return out
    def list(self):
        with self.lock:return sorted((self.status(p.name) for p in self.root.iterdir() if p.is_dir() and ID.fullmatch(p.name) and not p.is_symlink() and (p/'input.json').is_file()),key=lambda x:x['created'],reverse=True)
    def report(self,i):
        with self.lock:
            self.refresh();p=self.folder(i)
            if self.active==i:raise ValueError('Job is still running.')
            return unpack(p/'report.json')
    def delete(self,i):
        import shutil
        with self.lock:
            self.refresh();p=self.folder(i)
            if self.active==i:raise ValueError('Cancel running job before deleting.')
            retry(lambda:shutil.rmtree(p))
    def shutdown(self):
        with self.lock:
            if self.active:self.cancel(self.active)

def final_evidence():
    p=ROOT/'data/final.json'
    if not p.exists():return {'status':'pending_final_research'}
    r=unpack(p)
    if r.get('schema')!='cfai2_d_final_evidence_v1' or r.get('smoke') is not False or r.get('source')!=FROZEN_SOURCE or {x['case'] for x in r.get('cases',[])}!=set(CASES):raise ValueError('Packaged final results contract mismatch.')
    return {'status':'audited_final_research','evidence':r}

def public_report(r):
    from .e2_data import histogram, profile_for_report
    # Browser report only: omit large path-level arrays, preserve exact underlying
    # metrics in downloadable full JSON. Annual example includes explicit action data.
    def compact(x):return {k:v for k,v in x.items() if k!='outcomes'}
    return {**r,'profile':profile_for_report(r),'final':[{**x,'visual_distribution':distribution(x['holdout']),'visual_histogram':histogram(x['holdout']),'refined':compact(x['refined']),'holdout':compact(x['holdout'])} for x in r['final']]}

def report_csv(r):
    b=io.StringIO(newline='');w=csv.writer(b);w.writerow(['policy','role','scope','path_count','mean_real_after_tax_wealth_CAD','PV_incurred_tax_CAD','worst5_mean_wealth_CAD','financial_success','policy_success','simultaneous_exact_lower_95','required_success','gate_met','unsupported_paths','property_rate','credit_rate','objective_labels'])
    for x in r['final']:
        h=x['holdout'];w.writerow([x['key'],x['role'],r.get('scope','interactive fictional research'),h['expected_paths'],h.get('mean_wealth'),h.get('mean_tax_pv'),h.get('lower_tail_wealth'),h.get('financial_success_rate'),h.get('policy_success_rate'),x['simultaneous_exact_lower_95'],h['minimum_success'],x['holdout_threshold_met'],h['unsupported_paths'],h.get('property_acquisition_rate'),h.get('credit_draw_rate'),' / '.join(x.get('objective_labels',[]))])
    return b.getvalue().encode('utf-8-sig')

class Server(ThreadingHTTPServer):
    daemon_threads=True
    def __init__(self,addr,jobs):super().__init__(addr,Handler);self.jobs=jobs;self.token=secrets.token_urlsafe(32)
    @property
    def origin(self):return f'http://127.0.0.1:{self.server_port}'

class Handler(BaseHTTPRequestHandler):
    server_version='CFAI-Local/2.0';sys_version=''
    def log_message(self,fmt,*args):pass # no financial content in request logs
    def send(self,status,data,mime='application/json; charset=utf-8',filename=None):
        if not isinstance(data,bytes):data=json.dumps(data,ensure_ascii=False,allow_nan=False).encode('utf-8')
        self.send_response(status);self.send_header('Content-Type',mime);self.send_header('Content-Length',str(len(data)));self.send_header('Cache-Control','no-store');self.send_header('X-Content-Type-Options','nosniff');self.send_header('Referrer-Policy','no-referrer');self.send_header('X-Frame-Options','DENY');self.send_header('Content-Security-Policy',"default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'")
        if filename:self.send_header('Content-Disposition',f'attachment; filename="{filename}"')
        self.end_headers();self.wfile.write(data)
    def local(self):
        return self.headers.get('Host')==f'127.0.0.1:{self.server.server_port}' and self.headers.get('Sec-Fetch-Site','none') not in ('cross-site','same-site') and self.headers.get('Origin',self.server.origin)==self.server.origin
    def auth(self):return self.local() and secrets.compare_digest(self.headers.get('X-CFAI-Token',''),self.server.token)
    def body(self):
        if self.headers.get('Content-Type','').split(';')[0]!='application/json':raise ValueError('JSON required.')
        n=int(self.headers.get('Content-Length','0'))
        if not 0<n<=LIMIT:raise ValueError('Request size exceeds limit or body missing.')
        return json.loads(self.rfile.read(n).decode('utf-8'),object_pairs_hook=_unique,parse_constant=_constant)
    def do_GET(self):
        if not self.local():return self.send(403,{'error':'Local origin required.'})
        path=urlsplit(self.path).path
        try:
            files={'/':('index.html','text/html; charset=utf-8'),'/app.js':('app.js','text/javascript; charset=utf-8'),'/d2.js':('d2.js','text/javascript; charset=utf-8'),'/e1.js':('e1.js','text/javascript; charset=utf-8'),'/e2.js':('e2.js','text/javascript; charset=utf-8'),'/style.css':('style.css','text/css; charset=utf-8')}
            if path in files:
                f,m=files[path];return self.send(200,(STATIC/f).read_bytes(),m)
            if path=='/api/bootstrap':return self.send(200,json_safe(dict(token=self.server.token,defaults=DEFAULTS,cases=[{k:case_row(c)[k] for k in ('case','role','retirement_age')} for c in CASES],registry={k:v.label for k,v in REGISTRY.items()},modes=MODES,methods=list(METHODS),parser_url=PARSER_URL,limitations=SCOPE)))
            if not self.auth():return self.send(403,{'error':'Local session token required.'})
            j=self.server.jobs
            if path=='/api/jobs':return self.send(200,j.list())
            if path=='/api/final-evidence':return self.send(200,final_evidence())
            if path=='/api/visual-evidence':return self.send(200,archived_visuals())
            if path=='/api/research-methodology':
                from .e2_data import research
                return self.send(200,research())
            m=re.fullmatch(r'/api/(final-evidence/(C2-0[1-6])|jobs/([a-f0-9]{32}))/annual/([0-3])',path)
            if m:
                from .e2_data import annual_csv
                _,case,jid,idx=m.groups();i=int(idx)
                if case:
                    policies=next(x['policies'] for x in final_evidence()['evidence']['cases'] if x['case']==case)
                else:policies=j.report(jid)['final']
                if i>=len(policies):raise ValueError('Unknown policy.')
                return self.send(200,annual_csv(policies[i]),'text/csv; charset=utf-8','cfai_annual_schedule.csv')
            if path in ('/api/final-evidence/csv','/api/final-evidence/json'):
                final=final_evidence()
                if final['status']!='audited_final_research':raise ValueError('Final academic evidence has not been imported.')
                r=final['evidence']
                if path.endswith('/csv'):
                    from .final_reports import comparison_csv
                    return self.send(200,comparison_csv(r),'text/csv; charset=utf-8','cfai_final_six_case_comparison.csv')
                return self.send(200,json.dumps(r,ensure_ascii=False,indent=2).encode('utf-8'),'application/json; charset=utf-8','cfai_audited_final_evidence.json')
            m=re.fullmatch(r'/api/final-evidence/(C2-0[1-6])/plan/([0-3])',path)
            if m:
                final=final_evidence()
                if final['status']!='audited_final_research':raise ValueError('Final academic evidence has not been imported.')
                evidence=final['evidence'];case,idx=m.groups();row=next(x for x in evidence['cases'] if x['case']==case);i=int(idx)
                if i>=len(row['policies']):raise ValueError('Unknown policy.')
                x=row['policies'][i]
                if 'action_plan' not in x:raise ValueError('Reimport audited evidence with the D.2 importer for action-plan exports.')
                return self.send(200,render_plan(x,case=case,scope=evidence['scope'],limitations=SCOPE,method=evidence['method']).encode('utf-8'),'text/html; charset=utf-8',f'cfai_{case}_policy_{i}.html')
            m=re.fullmatch(r'/api/jobs/([a-f0-9]{32})/plan/([0-3])',path)
            if m:
                jid,idx=m.groups();r=j.report(jid);i=int(idx)
                if i>=len(r['final']):raise ValueError('Unknown policy.')
                x=r['final'][i]
                if 'action_plan' not in x:raise ValueError('This job predates D.2. Create a D.2 job for full action-plan exports.')
                return self.send(200,render_plan(x,case=r['case'],scope=r['scope'],limitations=r['limitations'],method=r['contract']['method']).encode('utf-8'),'text/html; charset=utf-8',f'cfai_{r["case"]}_policy_{i}.html')
            m=re.fullmatch(r'/api/jobs/([a-f0-9]{32})(?:/(report|json|csv|plan))?',path)
            if m:
                i,kind=m.groups()
                if not kind:return self.send(200,j.status(i))
                r=j.report(i)
                if kind=='report':return self.send(200,public_report(r))
                if kind=='plan':
                    if any('action_plan' not in x for x in r['final']):raise ValueError('This job predates D.2. Create a D.2 job for full action-plan exports.')
                    return self.send(200,('# CFAI fictional interactive action plans\n'+r['scope']+'\n'+''.join(markdown(x) for x in r['final'])).encode('utf-8'),'text/markdown; charset=utf-8','cfai_action_plans.md')
                if kind=='csv':return self.send(200,report_csv(r),'text/csv; charset=utf-8','cfai_strategy_comparison.csv')
                return self.send(200,json.dumps(r,ensure_ascii=False,indent=2).encode(),'application/json; charset=utf-8','cfai_full_research_report.json')
            return self.send(404,{'error':'Not found.'})
        except (ValueError,KeyError,TypeError,FileNotFoundError,ArithmeticError,NotImplementedError) as e:return self.send(400,{'error':str(e)[:1500]})
        except Exception:return self.send(500,{'error':'Local request failed; see application log.'})
    def do_POST(self):
        if not self.auth() or self.headers.get('Origin')!=self.server.origin:return self.send(403,{'error':'Local session token required.'})
        try:
            path=urlsplit(self.path).path;d=self.body();j=self.server.jobs
            if path=='/api/preview':return self.send(200,preview(resolve(d)))
            if path=='/api/import-profile':
                if set(d)!={'text'} or not isinstance(d['text'],str) or len(d['text'].encode('utf-8'))>262144:raise ValueError('Bounded profile JSON required.')
                selection=json.loads(d['text'],object_pairs_hook=_unique,parse_constant=_constant)
                return self.send(200,dict(selection=selection,preview=preview(resolve(selection))))
            if path=='/api/stage-slip':
                if set(d)!= {'text','fictional','prior_digests'} or not isinstance(d['text'],str) or not isinstance(d['prior_digests'],list) or len(d['prior_digests'])>100:raise ValueError('Invalid slip staging request.')
                return self.send(200,stage_slip(d['text'].encode('utf-8'),fictional=d['fictional'],prior_digests=d['prior_digests']))
            if path=='/api/jobs':
                if set(d)!= {'selection','mode','method','fictional'} or d['fictional'] is not True:raise ValueError('Confirm fictional research data.')
                if d['method']!='hybrid':raise ValueError('CFAI automatically uses the approved primary optimizer.')
                return self.send(201,{'id':j.start(d['selection'],d['mode'],'hybrid')})
            m=re.fullmatch(r'/api/jobs/([a-f0-9]{32})/explain',path)
            if m:
                if set(d)!={'index','use_model'}:raise ValueError('Select a policy and explicit explanation mode.')
                return self.send(200,explain(j.report(m.group(1)),d['index'],d['use_model']))
            m=re.fullmatch(r'/api/jobs/([a-f0-9]{32})/(cancel|resume|delete)',path)
            if m and d=={}:
                i,act=m.groups();getattr(j,act)(i);return self.send(200,{'ok':True})
            return self.send(404,{'error':'Not found.'})
        except (ValueError,KeyError,TypeError,FileNotFoundError,ArithmeticError,NotImplementedError) as e:return self.send(400,{'error':str(e)[:1500]})
        except Exception:return self.send(500,{'error':'Local request failed; inspect the input and worker log.'})

def main():
    p=argparse.ArgumentParser();p.add_argument('--port',type=int,default=8766);p.add_argument('--no-browser',action='store_true');a=p.parse_args();jobs=Jobs(ROOT/'workspace/release_d/jobs');server=Server(('127.0.0.1',a.port),jobs)
    # Prevent two server processes from using same workspace; exclusive lock file.
    lock=jobs.root/'.server.lock'
    try:fd=os.open(lock,os.O_CREAT|os.O_EXCL|os.O_WRONLY)
    except FileExistsError:server.server_close();raise SystemExit('Workspace lock exists. Close previous app; if it crashed, verify no worker is running before removing workspace/release_d/jobs/.server.lock.')
    os.write(fd,str(os.getpid()).encode());os.close(fd)
    print('CFAI 2.0 fictional research application: '+server.origin,flush=True)
    if not a.no_browser:webbrowser.open(server.origin)
    try:server.serve_forever()
    except KeyboardInterrupt:pass
    finally:jobs.shutdown();server.server_close();lock.unlink(missing_ok=True)
if __name__=='__main__':main()
