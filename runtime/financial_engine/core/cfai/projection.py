"""Authoritative restricted Phase 5D evaluation boundary.

One lifetime evaluator for research consumers, with restricted terminal
liquidation. Restricted deterministic objective scores; no optimizer or statistical probabilities yet. Explicitly rejected cases
must never be silently dropped from a Monte Carlo denominator.
"""
from dataclasses import asdict, dataclass
from decimal import Decimal as D, Context, ROUND_HALF_EVEN, localcontext
from functools import lru_cache
from hashlib import sha256
from importlib.resources import files
import json
import platform
from typing import Literal
import pydantic
from pydantic import BaseModel, ConfigDict, ValidationError
from .intake import IntakeProfile
from .models import Strategy, Money
from .economics import EconomicPath, portfolio_return, UnsupportedEconomicRounding
from .parameters import ParameterProvider, Indexation, ACTIVE
from .lifecycle import LifecycleContext, LifecycleYear, project_lifecycle, validate
from .registered import from_profile
from .investments import Position, UnsupportedLossSale
from .multi_pool import SyntheticTaxablePortfolio, UnsupportedZeroValuePool
from .multi_pool_annual import ANNUAL_POLICY, project_multi_pool_lifecycle
from .multi_pool_terminal import terminal_multi_pool
from .terminal import TerminalValuation, TerminalUnsupported, terminal_liquidation

from .objectives import LifetimeMetrics, lifetime_metrics

VERSION = '5h.6'
DECIMAL_CONTEXT = Context(prec=28, rounding=ROUND_HALF_EVEN)


def _canonical(value):
    return json.dumps(value, sort_keys=True, separators=(',', ':'), ensure_ascii=True,
                      allow_nan=False, default=lambda v: str(v) if isinstance(v,D) else _unsupported(v))


def _unsupported(v):
    raise TypeError(f'not serializable: {type(v).__name__}')


def _hash(value):
    return sha256(_canonical(value).encode()).hexdigest()


def _unique(pairs):
    result={}
    for k,v in pairs:
        if k in result: raise ValueError(f'duplicate JSON key: {k}')
        result[k]=v
    return result


def _constant(v):
    raise ValueError(f'non-finite JSON constant: {v}')


class ProjectionRejected(ValueError):
    """Known input/coverage failure, not a financial performance outcome."""
    def __init__(self, code, message, status='invalid_request'):
        super().__init__(message)
        self.code=code
        self.status=status


class SyntheticInvestmentPolicy(BaseModel):
    """Fixed research scenario, not a strategy gene or real-client inference."""
    model_config=ConfigDict(extra='forbid',frozen=True,strict=True)
    assumption: Literal['synthetic_distinct_instruments_dec31_only_no_other_acquisitions_v1']
    opening_equity_value: Money
    opening_equity_acb: Money

    def opening(self, aggregate: Position):
        return SyntheticTaxablePortfolio.from_synthetic_aggregate(aggregate,
            equity_value=self.opening_equity_value,equity_acb=self.opening_equity_acb)


class ProjectionRequest(BaseModel):
    model_config=ConfigDict(extra='forbid',frozen=True,strict=True)
    schema_version: Literal['1.0']='1.0'
    client_profile: IntakeProfile
    strategy: Strategy
    economic_path: EconomicPath
    financial_parameters: Indexation
    context: LifecycleContext
    horizon_age: int=95
    purpose: Literal['research','diagnostic']='research'
    terminal_loss_sale_confirmed: bool=False
    synthetic_investments: SyntheticInvestmentPolicy | None=None

    @classmethod
    def from_json(cls, payload: str | bytes):
        """Reject duplicate keys before Pydantic's structural validation.
        Use JSON decimal strings, not binary float conversion in Python.
        """
        try:
            json.loads(payload, object_pairs_hook=_unique, parse_constant=_constant)
            with localcontext(DECIMAL_CONTEXT):
                return cls.model_validate_json(payload, strict=True)
        except NotImplementedError as e:
            raise ProjectionRejected('unsupported_request',str(e),'unsupported') from e
        except (ValueError, TypeError) as e:
            raise ProjectionRejected('request_schema',str(e)) from e

    def canonical_json(self):
        return _canonical(self.model_dump(mode='json',exclude={'synthetic_investments'} if self.synthetic_investments is None else None))

    @property
    def request_digest(self):
        return sha256(self.canonical_json().encode()).hexdigest()


@lru_cache(maxsize=1)
def engine_fingerprint():
    """Hash shipped package code and data, not host paths or generated results.
    Cached per process: restart after editing code or reference data.
    """
    root=files('cfai')
    entries={}
    for path in sorted(root.iterdir(), key=lambda p:p.name):
        if path.is_file() and path.name.endswith('.py'):
            entries[path.name]=sha256(path.read_bytes()).hexdigest()
    for path in sorted(root.joinpath('data').iterdir(), key=lambda p:p.name):
        if path.is_file() and path.name.endswith(('.json','.csv')):
            entries['data/'+path.name]=sha256(path.read_bytes()).hexdigest()
    return _canonical({'files':entries,'digest':_hash(entries)})


def _reject(code, message, status='unsupported'):
    raise ProjectionRejected(code,message,status)


def _preflight(q, provider):
    p,s,c,path=q.client_profile,q.strategy,q.context,q.economic_path
    end=p.birth_year+q.horizon_age
    if not 2026-p.birth_year<=q.horizon_age<=95:
        _reject('horizon','horizon must be current calendar-year age through age 95','invalid_request')
    if end>=2026+len(path.years):
        _reject('path_coverage','economic path does not cover inclusive horizon','invalid_request')
    if q.purpose=='research' and c.gis_special_assessments:
        _reject('unreconciled_gis','special GIS statements require reconciliation; diagnostic use only')
    a=p.accounts
    if q.synthetic_investments is not None:
        if q.terminal_loss_sale_confirmed:
            _reject('synthetic_loss_override','synthetic policy cannot combine with legacy loss attestation','invalid_request')
        if c.foreign_withholding_rate is not None:
            _reject('synthetic_tax_coverage','multi-pool policy excludes FTC')
        try: q.synthetic_investments.opening(Position(a.taxable,a.taxable_acb))
        except ValueError as e: _reject('synthetic_opening',str(e),'invalid_request')
    if any(getattr(a,k) is not None for k in ('taxable_interest_share','taxable_eligible_dividend_share','taxable_foreign_income_share')):
        _reject('taxable_composition','client-specific taxable distribution composition is not used by the economic adapter')
    if a.rrif_elected_spouse_birth_year is not None:
        _reject('spouse_rrif_history','spouse RRIF age election needs verified birthday history')
    if p.status=='employee' and p.business_net_income or p.status=='self_employed' and p.employment_income:
        _reject('income_status','use mixed status for simultaneous sources','invalid_request')
    if p.status=='mixed' and not (p.employment_income and p.business_net_income):
        _reject('income_status','mixed status requires both income sources','invalid_request')
    if c.birthday_jan1 and p.birth_month!=1:
        _reject('birthdate','January 1 flag conflicts with birth month','invalid_request')
    try:
        cs,os=validate(p,s,c)
        if c.gis_correction is not None and (end<2027 or any(i.year>end for i in c.gis_correction.installments)): raise ValueError("GIS correction settlement outside diagnostic horizon")
        from_profile(p,supported_history_confirmed=c.supported_history_confirmed,birthday_jan1=c.birthday_jan1)
        Position(a.taxable,a.taxable_acb)
    except NotImplementedError as e:
        _reject('lifecycle_coverage',str(e))
    except ValueError as e:
        _reject('profile_strategy',str(e),'invalid_request')
    if c.gis_mode=='regular_prior_income':
        if os<=(2026,6) and c.income_2024 is None and not c.gis_special_assessments:
            _reject('gis_history','2024 GIS-assessed income required','invalid_request')
        if os<=(2027,6) and end>=max(2026,os[0]) and c.income_2025 is None and p.prior_year_gis_income is None and not c.gis_special_assessments:
            _reject('gis_history','2025 GIS-assessed income required','invalid_request')
        if end>=max(2027,os[0]) and c.gis_future_policy=='reject':
            _reject('future_gis','explicit future GIS policy required')
        if c.gains_policy and end>=max(2027,os[0]) and c.gains_policy.future_policy=='reject':
            _reject('future_gains','explicit future GAINS policy required')
    # Preflight scenario parameters and used allocations only. Do not conflate
    # invalid scenario geometry with an economically unfunded outcome.
    for y in range(2026,end+1):
        try:
            provider.for_year(y); provider.limits(y+1)
        except ValueError as e:
            _reject('parameter_scenario',f'{y}: {e}','unsupported_scenario')
        working=p.status!='retired' and y-p.birth_year<s.retirement_age
        equity=s.equity_working if working else s.equity_retired
        try:
            portfolio_return(path.assumptions,path.at(y),equity,taxable=False)
            portfolio_return(path.assumptions,path.at(y),equity,taxable=True)
        except ValueError as e:
            _reject('economic_scenario',f'{y}: {e}','unsupported_scenario')
    return cs,os


def _row_record(row):
    r=row.annual
    return {**asdict(row),'derived':{'age':r.tax.retirement.age_at_year_end,
        'closing_financial_net_worth':r.closing.net_worth,'closing_comprehensive_net_worth':r.closing.comprehensive_net_worth,'closing_liabilities':r.closing.liabilities,
        'income_tax_assessed':r.tax.total_income_tax,'payroll_assessed':r.tax.payroll.total,
        'cwb_cash':r.tax.cwb_cash_total,'unmet_expenses':r.unmet_expenses,'fully_funded':r.fully_funded}}


@dataclass(frozen=True)
class ProjectionResult:
    request: ProjectionRequest
    rows: tuple[LifecycleYear,...]
    manifest_json: str
    terminal: TerminalValuation | None = None
    terminal_status: str = "not_assessed"
    terminal_reason: str | None = None
    objectives: LifetimeMetrics | None = None
    investment_trace: tuple = ()
    @property
    def manifest(self): return json.loads(self.manifest_json)
    @property
    def closing_state(self): return self.rows[-1].annual.closing
    @property
    def opening_financial_net_worth(self):
        p=self.request.client_profile;a=p.accounts
        with localcontext(DECIMAL_CONTEXT):
            return a.cash+a.rrsp+a.tfsa+a.rrif+a.fhsa+a.taxable-sum((d.balance for d in p.debts),D(0))-(p.residence.mortgage.balance if p.residence and p.residence.mortgage else D(0))
    @property
    def final_financial_net_worth(self):
        with localcontext(DECIMAL_CONTEXT): return self.closing_state.net_worth
    @property
    def objective_ready(self): return self.objectives is not None and self.objectives.minimization_vector is not None
    @property
    def summary(self):
        with localcontext(DECIMAL_CONTEXT):
            last=self.rows[-1]
            return {'years':len(self.rows),'first_year':self.rows[0].year,'last_year':last.year,
                    'opening_financial_net_worth':self.opening_financial_net_worth,
                    'terminal_pre_liquidation_nominal':self.final_financial_net_worth,
                    'opening_comprehensive_net_worth':self.opening_financial_net_worth+(self.request.client_profile.residence.market_value if self.request.client_profile.residence else D(0)),
                    'terminal_home_value':self.closing_state.home_value,
                    'terminal_comprehensive_net_worth':self.closing_state.comprehensive_net_worth,
                    'terminal_pre_liquidation_real':self.request.economic_path.real_closing(self.final_financial_net_worth,last.year),
                    'years_unfunded':sum(not r.annual.fully_funded for r in self.rows),
                    'years_unmet_expenses':sum(r.annual.unmet_expenses>0 for r in self.rows),
                    'first_unfunded_year':next((r.year for r in self.rows if not r.annual.fully_funded),None),
                    'terminal_status':self.terminal_status,'terminal_reason':self.terminal_reason,
                    'terminal_after_tax_nominal':self.terminal.after_tax_net_worth if self.terminal else None,
                    'terminal_after_tax_financial_nominal':self.terminal.after_tax_net_worth-self.terminal.retained_home_value if self.terminal else None,
                    'terminal_after_tax_real':self.request.economic_path.real_closing(self.terminal.after_tax_net_worth,last.year) if self.terminal else None,
                    'terminal_incremental_income_tax':self.terminal.incremental_income_tax if self.terminal else None,
                    'terminal_incremental_cwb_cash':self.terminal.incremental_cwb_cash if self.terminal else None,
                    'objective_ready':self.objective_ready,
                    'objective_status':self.objectives.objective_status if self.objectives else 'not_assessed',
                    'lifetime_income_tax_pv':self.objectives.lifetime_income_tax_pv if self.objectives else None,
                    'retirement_funding_ratio':self.objectives.retirement_funding_ratio if self.objectives else None}
    def to_json(self):
        """Full audit report. Contains private financial inputs: store locally."""
        with localcontext(DECIMAL_CONTEXT):
            record={'manifest':self.manifest,'summary':self.summary,'annual_results':[_row_record(r) for r in self.rows],'terminal_valuation':asdict(self.terminal) if self.terminal else None,'lifetime_metrics':asdict(self.objectives) if self.objectives else None}
            if self.investment_trace: record['investment_trace']=_pool_records(self.investment_trace)
            return _canonical(record)


def _pool_records(trace):
    # Preserve every pool posting; dates serialized explicitly, Decimal stays exact.
    return [dict(portfolio=asdict(x.portfolio),target_equity=x.target_equity,
                 settlement_date=x.settlement_date.isoformat(),assumption=x.assumption,terminal_cash_retention=x.terminal_cash_retention) for x in trace]


def _notes(q):
    c=q.context
    notes=['terminal_same_year_liquidation_not_estate','terminal_ordinary_tax_excludes_amt_and_carrybacks','terminal_no_post_horizon_benefits','restricted_objectives_amt_screen_not_full_amt','assumed_no_historical_amt_carryover','sustainability_is_funding_ratio_not_probability',
           'constant_statutory_indexation_separate_from_economic_path','ordinary_restricted_ontario_individual',
           'fixed_age65_cpp_anchor','calendar_year_retirement','taxable_pooled_identical_property_approximation','taxable_purchases_end_year_no_trade_level_rebalancing','unattested_loss_sales_not_modeled',
           'final_2026_forms_not_reconciled']
    if c.ordinary_amt:
        notes=[n for n in notes if n not in ('terminal_ordinary_tax_excludes_amt_and_carrybacks','restricted_objectives_amt_screen_not_full_amt','assumed_no_historical_amt_carryover')]
        notes.extend(['ordinary_amt_2025_form_current_policy_scenario','amt_opening_vintages_explicit','amt_credit_not_terminal_asset','terminal_no_carrybacks','foreign_amt_interaction_restricted'])
    if c.foreign_withholding_rate is not None: notes.append('single_country_gross_foreign_income_flat_withholding_worldwide_income_tax_objective')
    else: notes.append('foreign_withholding_not_modeled')
    if q.client_profile.residence: notes.extend(['existing_home_retained_not_liquidated','housing_costs_in_expenses_exclude_debt_service','monthly_mortgage_annual_budget_timing','constant_renewal_rate_scenario_no_lender_default_remedies'])
    if q.strategy.fhsa_share or q.strategy.fhsa_rrsp_transfer_target or q.client_profile.accounts.fhsa_open_year is not None: notes.extend(['fhsa_ordinary_attested_history_no_home_purchase','fhsa_open_base_year_only','fhsa_no_reparticipation_after_taxable_withdrawal','fhsa_deduction_capped_at_nonnegative_net_income','fhsa_cash_before_direct_rrsp_transfer'])
    if q.strategy.retirement_draw_real: notes.append('retired_gross_draw_target_not_tax_bracket_optimizer')
    if c.gis_mode=='exclude': notes.append('gis_explicitly_excluded')
    elif c.gis_future_policy=='indexed_q4': notes.append('gis_future_indexed_scenario')
    if c.gains_policy is None: notes.append('gains_not_assessed')
    elif c.gains_policy.future_policy=='frozen_q4': notes.append('gains_future_frozen_scenario')
    if c.cwb_policy is None: notes.append('cwb_not_assessed')
    else: notes.append('cwb_current_policy_annual_settlement_no_automatic_advances')
    if c.lift_ordinary_eligible is None: notes.append('lift_not_assessed')
    if c.gis_special_assessments: notes.append('special_gis_correction_diagnostic_only' if c.gis_correction else 'special_gis_unreconciled_diagnostic_only')
    if c.cpp_earnings_policy is not None: notes.append('cpp_earnings_estimate_annual_uniform_history_not_official_entitlement')
    if q.financial_parameters.ontario_collision_policy=='cap_empty_brackets': notes.append('ontario_bracket_collision_scenario_cap')
    if q.synthetic_investments is not None:
        notes=[n for n in notes if n not in ('taxable_pooled_identical_property_approximation','unattested_loss_sales_not_modeled','taxable_purchases_end_year_no_trade_level_rebalancing')]
        notes.extend(['synthetic_distinct_instrument_cost_bases','dec31_cash_flow_only_no_external_identical_acquisitions','terminal_final_day_taxable_surplus_held_in_cash','terminal_same_day_acquisition_loss_conflicts_excluded','synthetic_opening_fixed_not_real_portfolio'])
    return notes


def project_request(request: ProjectionRequest) -> ProjectionResult:
    if not isinstance(request,ProjectionRequest): _reject('request_type','ProjectionRequest required','invalid_request')
    if ACTIVE.get() is not None: raise RuntimeError('projection cannot run inside active annual parameter scope')
    with localcontext(DECIMAL_CONTEXT):
        # model_copy(update=...) bypasses Pydantic validation; rebuild from JSON.
        q=ProjectionRequest.from_json(request.canonical_json())
        pp=ParameterProvider(q.financial_parameters)
        cs,os=_preflight(q,pp)
        trace=()
        try:
            if q.synthetic_investments is None:
                rows=project_lifecycle(q.client_profile,q.strategy,q.context,q.economic_path,pp,end_age=q.horizon_age)
            else:
                a=q.client_profile.accounts
                lifecycle=project_multi_pool_lifecycle(q.client_profile,q.strategy,q.context,q.economic_path,pp,
                    opening=q.synthetic_investments.opening(Position(a.taxable,a.taxable_acb)),assumption=ANNUAL_POLICY,end_age=q.horizon_age,hold_terminal_cash=True)
                rows,trace=lifecycle.rows,lifecycle.investments
        except UnsupportedEconomicRounding as e:
            _reject('economic_rounding',str(e),'unsupported_scenario')
        except (NotImplementedError, UnsupportedLossSale, UnsupportedZeroValuePool) as e:
            _reject('settlement_coverage',str(e))
        expected=tuple(range(2026,q.client_profile.birth_year+q.horizon_age+1))
        if tuple(r.year for r in rows)!=expected: raise ArithmeticError('projection chronology violated')
        path_digest=q.economic_path.digest
        for r in rows:
            a=r.annual
            if (a.closing.registered.year!=r.year+1 or a.cash_reconciliation_error or a.reconciliation_error or a.closing.cash<0
                or a.parameter_digest!=pp.for_year(r.year).digest or a.economic_digest!=path_digest
                or a.tax.retirement.age_at_year_end!=r.year-q.client_profile.birth_year):
                raise ArithmeticError(f'projection audit failure: {r.year}')
        terminal=None; terminal_status="completed"; terminal_reason=None
        try:
            if q.context.gis_special_assessments:
                raise TerminalUnsupported("diagnostic special GIS and correction scenarios not ranked")
            terminal=terminal_multi_pool(trace[-1],pp) if trace else terminal_liquidation(rows[-1].annual,pp,loss_sale_confirmed=q.terminal_loss_sale_confirmed)
        except TerminalUnsupported as e:
            terminal_status="unsupported"; terminal_reason=str(e)
        objectives=lifetime_metrics(q,rows,terminal)
        fingerprint=json.loads(engine_fingerprint())
        outputs=[_row_record(r) for r in rows]
        request_data=json.loads(q.canonical_json())
        comparison_inputs={k:v for k,v in request_data.items() if k!='strategy'}
        manifest={'version':VERSION,'request':request_data,'request_digest':q.request_digest,
                  'strategy_digest':_hash(request_data['strategy']),
                  'comparison_id':_hash({'fixed_inputs':comparison_inputs,'engine':fingerprint['digest'],'decimal':'28_HALF_EVEN','version':VERSION}),
                  'engine':fingerprint,'evaluation_id':_hash({'request':q.request_digest,'engine':fingerprint['digest'],'decimal':'28_HALF_EVEN','version':VERSION}),
                  'economic_path_digest':path_digest,'output_digest':_hash(outputs),
                  'terminal_digest':_hash(asdict(terminal) if terminal else None),'terminal_status':terminal_status,'terminal_reason':terminal_reason,
                  'parameter_snapshots':[{'year':r.year,'digest':r.annual.parameter_digest,'status':r.annual.parameter_status,'next_limits':asdict(pp.limits(r.year+1))} for r in rows],
                  'cpp_start':cs,'oas_start':os,'warnings':_notes(q),'objective_ready':objectives.minimization_vector is not None,'objective_digest':_hash(asdict(objectives)),
                  'runtime':{'python':platform.python_version(),'pydantic':pydantic.__version__,'decimal_precision':28,'decimal_rounding':'ROUND_HALF_EVEN'}}
        if trace: manifest['investment_trace_digest']=_hash(_pool_records(trace))
        return ProjectionResult(q,rows,_canonical(manifest),terminal,terminal_status,terminal_reason,objectives,trace)


def project(*,client_profile: IntakeProfile,strategy: Strategy,economic_path: EconomicPath,
            financial_parameters: ParameterProvider,context: LifecycleContext,horizon_age=95,purpose='research',terminal_loss_sale_confirmed=False,synthetic_investments=None):
    """Typed convenience wrapper. JSON callers use ProjectionRequest.from_json."""
    if not isinstance(financial_parameters,ParameterProvider): _reject('parameter_type','ParameterProvider required','invalid_request')
    try:
        request=ProjectionRequest(client_profile=client_profile,strategy=strategy,economic_path=economic_path,
                financial_parameters=financial_parameters.assumptions,context=context,horizon_age=horizon_age,purpose=purpose,terminal_loss_sale_confirmed=terminal_loss_sale_confirmed,synthetic_investments=synthetic_investments)
    except ValidationError as e:
        raise ProjectionRejected('request_schema',str(e)) from e
    return project_request(request)


@dataclass(frozen=True)
class Evaluation:
    status: Literal['completed','invalid_request','unsupported','unsupported_scenario']
    result: ProjectionResult | None=None
    code: str | None=None
    message: str | None=None


def evaluate(request: ProjectionRequest) -> Evaluation:
    """Return only known coverage/input failures; programming errors propagate.
    A completed path can have unmet expenses or negative net worth. Never treat
    a rejected scenario as a funded path, or drop it from statistical summaries.
    """
    try: return Evaluation('completed',project_request(request))
    except ProjectionRejected as e: return Evaluation(e.status,code=e.code,message=str(e))


def replay_report(payload: str | bytes) -> ProjectionResult:
    """Verify stored request, model and annual rows; rerun using exact model.

    Refuse stale/tampered reports instead of assuming reproducibility. Runtime
    versions are recorded but may differ if all financial output matches.
    """
    try:
        report=json.loads(payload,object_pairs_hook=_unique,parse_constant=_constant)
        m=report['manifest']
        if not isinstance(m,dict) or not isinstance(report['summary'],dict) or not isinstance(report['annual_results'],list) or not isinstance(m['evaluation_id'],str):
            _reject('report_schema','invalid projection report structure','invalid_request')
        request=ProjectionRequest.from_json(_canonical(m['request']))
        if m['request_digest']!=request.request_digest or m['output_digest']!=_hash(report['annual_results']) or m['terminal_digest']!=_hash(report['terminal_valuation']) or m['objective_digest']!=_hash(report['lifetime_metrics']):
            _reject('report_digest','stored request or annual results fail digest check','invalid_request')
        if request.synthetic_investments is not None:
            if m.get('investment_trace_digest')!=_hash(report['investment_trace']):
                _reject('report_digest','stored investment trace fails digest check','invalid_request')
        elif 'investment_trace' in report or 'investment_trace_digest' in m:
            _reject('report_schema','unexpected synthetic investment trace','invalid_request')
        if m['engine']!=json.loads(engine_fingerprint()):
            _reject('report_engine','report was produced by a different model or data snapshot','unsupported_scenario')
    except ProjectionRejected:
        raise
    except (KeyError, TypeError, ValueError) as e:
        raise ProjectionRejected('report_schema','invalid projection report') from e
    result=project_request(request)
    current=json.loads(result.to_json())
    if (m['evaluation_id']!=result.manifest['evaluation_id'] or m['output_digest']!=result.manifest['output_digest']
        or report.get('investment_trace')!=current.get('investment_trace') or report['summary']!=current['summary'] or report['terminal_valuation']!=current['terminal_valuation'] or report['lifetime_metrics']!=current['lifetime_metrics']
        or {k:v for k,v in m.items() if k!='runtime'}!={k:v for k,v in current['manifest'].items() if k!='runtime'}):
        raise ArithmeticError('stored report differs from fresh evaluation')
    return result
