"""Scoped, single-process evaluator acceleration. No frozen module edits.
The scope serializes local calls; use independent worker processes for concurrency.
Parameter modules are returned as independent copies, not shared mutable objects.
"""
from contextlib import contextmanager
from functools import lru_cache
from threading import RLock
from decimal import getcontext
from copy import deepcopy
from cfai import mortgage,parameters,economics
import json

_LOCK=RLock()
_rate=mortgage.monthly_rate
_data=parameters.YearParameters.data
_digest=economics.EconomicPath.digest

@lru_cache(maxsize=8192)
def _rate_cache(rate,rounding,emin,emax,clamp,traps):
    return _rate(rate)

@lru_cache(maxsize=256)
def _modules(payload):return json.loads(payload)['modules']

def rate_cached(rate):
    # Invalid input still follows the original validator. Decimal context affects
    # the fractional power; include all result-relevant inherited settings.
    from decimal import Decimal
    if type(rate)!=Decimal or not rate.is_finite() or not 0<=rate<=1:return _rate(rate)
    c=getcontext()
    return _rate_cache(rate,c.rounding,c.Emin,c.Emax,c.clamp,tuple(c.traps.items()))

@contextmanager
def accelerated():
    with _LOCK:
        prev=(mortgage.monthly_rate,parameters.YearParameters.data,economics.EconomicPath.digest)
        digests={}
        def digest(path):
            k=id(path)
            if k not in digests:digests[k]=(path,_digest.fget(path))
            return digests[k][1]
        try:
            mortgage.monthly_rate=rate_cached
            parameters.YearParameters.data=lambda self,module:deepcopy(_modules(self.payload)[module])
            economics.EconomicPath.digest=property(digest)
            yield
        finally:
            mortgage.monthly_rate,parameters.YearParameters.data,economics.EconomicPath.digest=prev
