"""Explicit, versioned current-policy scenarios. Never a forecast of enacted future law.
The ContextVar is scoped to a single year, not mutable process-wide configuration.
"""
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from decimal import Decimal as D, ROUND_HALF_UP, ROUND_DOWN, localcontext
from functools import lru_cache
from hashlib import sha256
from importlib.resources import files
import json
from .ledger import cents
from .registered import limits_for, DATA as ACCOUNT_RULES

VERSION = '5c.1'
BASE = 2026
T4127 = 'https://www.canada.ca/en/revenue-agency/services/forms-publications/payroll/t4127-payroll-deductions-formulas/t4127-jan/t4127-jan-payroll-deductions-formulas-computer-programs.html'
LIMITS = 'https://www.canada.ca/en/revenue-agency/services/tax/registered-plans-administrators/pspa/mp-rrsp-dpsp-tfsa-limits-ympe.html'
OAS = 'https://www.canada.ca/en/services/benefits/publicpensions/old-age-security/payments.html'
MODULES = ('tax','credits','payroll','investment','retirement','cwb')
ACTIVE = ContextVar('cfai_parameter_snapshot', default=None)

@lru_cache(maxsize=None)
def _base_text(module):
    if module not in MODULES: raise ValueError('unknown parameter module')
    return files('cfai').joinpath(f'data/{module}_2026.json').read_text()

def baseline(module):
    return json.loads(_base_text(module))

def load_parameters(module, year):
    if type(year) is not int: raise ValueError('integer parameter year required')
    active=ACTIVE.get()
    if active is not None:
        if year != active.year: raise ValueError(f'parameter year mismatch: {year} != {active.year}')
        return active.data(module)
    if year != BASE: raise ValueError('unsupported year without explicit parameter scenario')
    return baseline(module)


def round_to(x, unit=1, mode=ROUND_HALF_UP):
    return str((x/D(unit)).quantize(D(1),rounding=mode)*D(unit))

@dataclass(frozen=True)
class Indexation:
    """Constant annual scenario inputs, not calibrated forecasts. Decimals as fractions.
    Nonnegative rates only for this first version; no deflation regime or policy shocks.
    """
    federal_cpi: D
    ontario_cpi: D
    wage_growth: D
    benefit_cpi: D
    tfsa_unrounded_2027: D = D('7500')
    ontario_collision_policy: str = 'reject'
    def __post_init__(self):
        for x in (self.federal_cpi,self.ontario_cpi,self.wage_growth,self.benefit_cpi):
            if not isinstance(x,D) or not x.is_finite() or not D(0)<=x<=D('.20'):
                raise ValueError('explicit finite Decimal indexation in [0,.20] required')
        if self.ontario_collision_policy not in ('reject','cap_empty_brackets'):
            raise ValueError('explicit supported Ontario bracket collision policy required')
        x=self.tfsa_unrounded_2027
        if not isinstance(x,D) or not x.is_finite() or not D('7250')<=x<D('7750'):
            raise ValueError('TFSA unrounded 2027 anchor must round to published $7500')

@dataclass(frozen=True)
class YearParameters:
    year: int
    payload: str
    @property
    def digest(self): return sha256(self.payload.encode()).hexdigest()
    def manifest(self): return json.loads(self.payload)
    def data(self,module): return self.manifest()['modules'][module]
    @property
    def provenance(self): return self.manifest()['provenance']
    @property
    def status(self): return self.manifest()['status']

@dataclass(frozen=True)
class ParameterProvider:
    assumptions: Indexation
    def __post_init__(self):
        if not isinstance(self.assumptions,Indexation): raise ValueError('explicit Indexation required')
    def limits(self, year):
        self._check(year,2200)
        a=self.assumptions
        with localcontext() as ctx:
            ctx.prec=40
            ctx.rounding=ROUND_HALF_UP
            rr=None if year<=2028 else D(round_to(D(ACCOUNT_RULES['rrsp_annual_limit']['2028'])*(1+a.wage_growth)**(year-2028)))
            tf=None if year<=2027 else D(round_to(a.tfsa_unrounded_2027*(1+a.federal_cpi)**(year-2027),500))
        return limits_for(year,projected_rrsp=rr,projected_tfsa=tf)
    @staticmethod
    def _check(year, upper=2199):
        if type(year) is not int or not BASE<=year<=upper: raise ValueError('unsupported parameter year')
    @lru_cache(maxsize=256)
    def for_year(self,year):
        self._check(year)
        with localcontext() as ctx:
            ctx.prec=40
            ctx.rounding=ROUND_HALF_UP
            return self._build(year)
    def _build(self,year):
        a=self.assumptions
        raw={m:baseline(m) for m in MODULES}
        provenance={}
        def leaves(obj,prefix):
            if isinstance(obj,dict):
                for k,v in obj.items():
                    if k in ('source','sources','verified_date','verified_as_of','status','year','jurisdiction'): continue
                    yield from leaves(v,f'{prefix}.{k}')
            elif isinstance(obj,list):
                for i,v in enumerate(obj): yield from leaves(v,f'{prefix}.{i}')
            else: yield prefix
        for module,data in raw.items():
            for p in leaves(data,module):
                provenance[p]={'status':'baseline_2026' if year==BASE else 'assumed_unchanged','anchor_year':BASE,'source':f'data/{module}_2026.json'}
        def put(module,path,value,status,anchor,source):
            obj=raw[module]; parts=path.split('.')
            for k in parts[:-1]: obj=obj[int(k)] if isinstance(obj,list) else obj[k]
            k=parts[-1]; obj[int(k) if isinstance(obj,list) else k]=str(value)
            provenance[module+'.'+path]={'status':status,'anchor_year':anchor,'source':source}
        if year>BASE:
            # Known 2027 values from T4127, not extrapolated from 2026.
            published=json.loads(files('cfai').joinpath('data/published_2027.json').read_text())
            known=published['overrides']
            for m,fields in known.items():
                for path,val in fields.items():
                    rate=(a.federal_cpi if path.startswith('federal') else a.ontario_cpi) if m in ('tax','credits') else a.wage_growth
                    fixed=path.endswith('rate')
                    unit=100 if m=='payroll' else 1
                    value=val if year==2027 or fixed else round_to(D(val)*(1+rate)**(year-2027),unit,ROUND_DOWN if m=='payroll' and path=='cpp.ympe' else ROUND_HALF_UP)
                    put(m,path,value,'published_2027' if year==2027 else 'assumed_unchanged' if fixed else 'projected_indexed',2027,T4127)
            # Credit rates, payroll exemption, upper ON brackets and other fixed-policy items remain unchanged.
            # Published index factors for 2027; specific amounts not verified in 2027 TD1/ON428.
            f=(1+D(published['federal_indexation']))*(1+a.federal_cpi)**(year-2027)
            o=(1+D(published['ontario_indexation']))*(1+a.ontario_cpi)**(year-2027)
            put('credits','ontario.reduction_dependent',round_to(D(raw['credits']['ontario']['reduction_dependent'])*o),'projected_indexed',2026,'2026 annual amount; 2027 TD1/ON428 pending')
            for k in ('federal_age_max','federal_age_threshold','ontario_age_max','ontario_age_threshold','ontario_pension_max','oas_recovery_threshold'):
                scale=o if k.startswith('ontario') else f
                put('retirement',k,round_to(D(raw['retirement'][k])*scale),'projected_indexed',2026,'2026 amount; 2027 published index factor; future rate assumption')
            # Published federal amounts supersede inferred rounding; carry forward current law.
            index_source='https://www.canada.ca/en/revenue-agency/services/tax/individuals/frequently-asked-questions-individuals/adjustment-personal-income-tax-benefit-amounts.html'
            for k,val in {'federal_age_max':'9448','federal_age_threshold':'47639','oas_recovery_threshold':'97801'}.items():
                put('retirement',k,val if year==2027 else round_to(D(val)*(1+a.federal_cpi)**(year-2027)), 'published_2027' if year==2027 else 'projected_indexed',2027,index_source)
            put('investment','ontario_noneligible_credit','0.019863','enacted_2027' if year==2027 else 'assumed_unchanged',2027,'https://www.ontario.ca/page/ontario-dividend-tax-credit')
            for k,val in {'single_max':'1709','single_phaseout':'28104','family_max':'2943','family_phaseout':'32064'}.items():
                put('cwb',k,val if year==2027 else round_to(D(val)*(1+a.federal_cpi)**(year-2027)), 'published_current_law_2027' if year==2027 else 'projected_indexed',2027,index_source)
            # CPP maximum is not an entitlement formula: wage-indexed planning proxy only.
            put('retirement','cpp_january_max_at_65',cents(D(raw['retirement']['cpp_january_max_at_65'])*(1+a.wage_growth)**(year-2026)),'projected_indexed',2026,'wage growth proxy; not official CPP maximum')
            # Start from Q4 2026. Q1 2027 increase published, rounded payment derived;
            # subsequent quarterly growth is a scenario, not the actual CPI lag formula.
            q_growth=(1+a.benefit_cpi)**(D(1)/4)
            for q in range(4):
                n=(year-2027)*4+q
                scale=(1+D(published['oas_q1_increase']))*q_growth**n
                status='derived_announced_increase' if n==0 else 'projected_indexed'
                for k in ('oas_65','oas_75'):
                    amount=cents(D(baseline('retirement')[k][3])*scale)
                    put('retirement',f'{k}.{q}',amount,status,2026,OAS)
                for cat,rows in baseline('retirement')['gis'].items():
                    for i,val in enumerate(rows[3]):
                        v=cents(D(val)*scale) if i==0 else round_to(D(val)*scale)
                        put('retirement',f'gis.{cat}.{q}.{i}',v,'projected_not_statutory',2026,'Approximate GIS parameter scaling; no official band table')
            # Cap only with explicit opt-in. Empty intervals are removed by the tax loader.
            # This is a scenario design choice, NOT a legal interpretation of future collisions.
            thresholds=raw['tax']['ontario']['thresholds']
            if any(D(x)>=D(y) for x,y in zip(thresholds,thresholds[1:])):
                if a.ontario_collision_policy=='reject':
                    raise ValueError('projected Ontario indexed threshold crosses fixed bracket; policy scenario needs revision')
                for i in (1,2):
                    if D(thresholds[i])>=D(150000):
                        uncapped=thresholds[i]
                        put('tax',f'ontario.thresholds.{i}','150000','projected_collision_cap',2027,'explicit cap scenario; not statutory interpretation')
                        provenance[f'tax.ontario.thresholds.{i}']['uncapped_value']=uncapped
        if year==2027:
            # T4127 explicitly lists these unchanged rates/amounts; retain separate provenance.
            for path in tuple(provenance):
                if path.startswith(('tax.federal.rates.','tax.ontario.rates.','credits.ontario.health_premium.','credits.ontario.surtax_rates.')) or path in ('tax.ontario.thresholds.3','tax.ontario.thresholds.4','credits.federal.credit_rate','credits.ontario.credit_rate','payroll.cpp.basic_exemption','payroll.cpp.first_additional_rate','payroll.cpp.second_additional_rate'):
                    provenance[path]={'status':'published_2027','anchor_year':2027,'source':T4127}
        for m in MODULES:
            raw[m]['year']=year
            if year>BASE:
                raw[m]['status']='mixed published and scenario parameters; inspect manifest'
                raw[m].pop('verified_date',None); raw[m].pop('verified_as_of',None)
        account_rules={k:ACCOUNT_RULES[k] for k in ('rrsp_earned_income_rate','fhsa_annual_limit','fhsa_carryforward_limit','fhsa_standard_lifetime_limit','rrif_modern_factors')}
        for path in leaves(account_rules,'accounts_rules'):
            provenance[path]={'status':'baseline_2026' if year==BASE else 'assumed_unchanged','anchor_year':BASE,'source':'data/accounts_2026.json'}
        lim=self.limits(year)
        next_lim=self.limits(year+1)
        for name in ('rrsp','tfsa'):
            projected=getattr(lim,name+'_projected')
            provenance[f'accounts.{name}']={'status':'projected_indexed' if projected else 'published','anchor_year':(2028 if name=='rrsp' else 2027) if projected else year,'source':LIMITS}
        for name in ('rrsp','tfsa'):
            projected=getattr(next_lim,name+'_projected')
            provenance[f'next_accounts.{name}']={'status':'projected_indexed' if projected else 'published','anchor_year':(2028 if name=='rrsp' else 2027) if projected else year+1,'source':LIMITS}
        provenance['credits.ontario.reduction_dependent']['caution']='CRA payroll $575 vs Ontario annual publications $554 in 2026; annual basis retained pending final ON428'
        payload={'version':VERSION,'year':year,'status':'baseline_restricted' if year==BASE else 'projection_mixed' if year==2027 else 'projection_unpublished', 'assumptions':{k:format(v.normalize(),'f') if isinstance(v,D) else v for k,v in vars(a).items()},'modules':raw,'accounts_rules':account_rules,'limits':{'rrsp':str(lim.rrsp),'tfsa':str(lim.tfsa),'rrsp_projected':lim.rrsp_projected,'tfsa_projected':lim.tfsa_projected},'next_limits':{'year':next_lim.year,'rrsp':str(next_lim.rrsp),'tfsa':str(next_lim.tfsa),'rrsp_projected':next_lim.rrsp_projected,'tfsa_projected':next_lim.tfsa_projected},'provenance':provenance,'scope':'Ontario ordinary restricted annual engine; no final statutory certification; GIS band tables not included'}
        return YearParameters(year,json.dumps(payload,sort_keys=True,separators=(',',':')))
    @contextmanager
    def activate(self,year):
        snapshot=self.for_year(year)
        token=ACTIVE.set(snapshot)
        try: yield snapshot
        finally: ACTIVE.reset(token)
