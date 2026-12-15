"""Restricted single-source, full-contribution-year CPP post-retirement benefit.

CPP Act ss. 53, 53.1, 53.2, 59.1. No initial retirement-pension year,
partial/elected coverage, mixed sources, QPP, credit splitting or disability.
Amounts are estimated only from explicitly attested correctly assessed earnings.
Connected only to the opt-in full-year cohort adapter (see H11).
"""
from dataclasses import dataclass
from decimal import Decimal as D
from typing import Mapping
from .ledger import cents
from .registered import money
from .retirement import cpp_factor

# CRA published earnings ceilings, not projected. Historical anchors for 5-year MPE average.
YMPE = {2021: D(61600), 2022: D(64900), 2023: D(66600), 2024: D(68500),
        2025: D(71300), 2026: D(74600), 2027: D(76700)}
YAMPE = {2024: D(73200), 2025: D(81200), 2026: D(85000), 2027: D(87400)}
Z=D(0)

@dataclass(frozen=True)
class PRBAccrual:
    contribution_year: int
    payment_year: int
    maximum_pensionable_earnings_average: D
    age_factor: D
    base_unrounded: D
    first_additional_unrounded: D
    second_additional_unrounded: D
    monthly: D
    provenance: str


def full_year_prb(*, contribution_year: int, pensionable_earnings: D,
                  payment_age_months: int, receiving_cpp_all_year: bool,
                  full_contribution_year: bool, ordinary_single_source_confirmed: bool,
                  ympe_by_year: Mapping[int,D] | None=None,
                  prior_yampe: D | None=None) -> PRBAccrual:
    """New PRB starting Jan of next year, using single source ordinary CPP earnings.

    Age in completed calculation months on January 1 of the payment year is
    supplied explicitly, not inferred from birth year alone. All CPP contributions
    correctly assessed; no QPP or commencement-year apportionment. For projected
    years callers must supply every unknown YMPE and the contribution-year YAMPE.
    """
    if type(contribution_year) is not int or not 2024<=contribution_year<=2199:
        raise ValueError('2024 or later contribution year required')
    if type(payment_age_months) is not int or not 61*12<=payment_age_months<=70*12+1:
        raise ValueError('ordinary full-year working recipient age required')
    if any(v is not True for v in (receiving_cpp_all_year,full_contribution_year,ordinary_single_source_confirmed)):
        raise NotImplementedError('PRB requires full-year recipient and ordinary correctly assessed single-source contributions')
    money(pensionable_earnings)
    year=contribution_year+1
    supplied=dict(ympe_by_year or {})
    values=[]; projected=False
    for y in range(year-4,year+1):
        v=YMPE.get(y)
        if v is not None:
            if y in supplied and supplied[y]!=v: raise ValueError('published YMPE cannot be overridden')
        else:
            v=supplied.get(y); projected=True
            if v is None: raise ValueError(f'missing projected YMPE {y}')
        money(v)
        if not v>3500: raise ValueError('YMPE must exceed exemption')
        values.append(v)
    prior_ympe=values[-2]
    if contribution_year in YAMPE:
        if prior_yampe is not None and prior_yampe!=YAMPE[contribution_year]: raise ValueError('published YAMPE cannot be overridden')
        prior_yampe=YAMPE[contribution_year]
    else:
        projected=True
        if prior_yampe is None: raise ValueError('missing projected YAMPE')
    money(prior_yampe)
    if prior_yampe<prior_ympe: raise ValueError('YAMPE below YMPE')
    mpe=sum(values,Z)/5
    factor=cpp_factor(min(60,payment_age_months-65*12))
    # Sections 53 and 53.1 restore the basic exemption to ordinary eligible
    # contribution earnings; earnings at/below exemption accrue no pension.
    first=min(pensionable_earnings,prior_ympe) if pensionable_earnings>D(3500) else Z
    second=max(Z,min(pensionable_earnings,prior_yampe)-prior_ympe)
    # F=1 (no provincial plan earnings) for positive relevant contributions.
    scale=mpe*factor/(12*prior_ympe)
    base=first*D('.00625')*scale
    additional=first*D('.00208')*scale
    extra=second*D('.00833')*scale
    return PRBAccrual(contribution_year,year,mpe,factor,base,additional,extra,
                      cents(base+additional+extra), 'projected_current_policy' if projected else 'reconstructed_published_limits')
