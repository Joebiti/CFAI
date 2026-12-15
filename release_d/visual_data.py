"""Frozen chart summaries and live report quantiles."""
from decimal import Decimal as D
from functools import lru_cache
from .intake import ROOT
from .storage import unpack

def distribution(report):
    """Linear empirical quantiles of valid terminal wealth; suppress incomplete banks."""
    rows=report.get('outcomes',[]); n=report.get('expected_paths')
    if not rows or len(rows)!=n or report.get('unsupported_paths') or any(r['status']!='valid' for r in rows):return None
    vals=sorted(D(str(r['wealth'])) for r in rows)
    def q(p):
        pos=D(len(vals)-1)*D(p);i=int(pos);f=pos-i
        return str(vals[i]+f*(vals[min(i+1,len(vals)-1)]-vals[i]))
    return {'count':len(vals),'p05':q('.05'),'p25':q('.25'),'p50':q('.5'),'p75':q('.75'),'p95':q('.95')}

@lru_cache(maxsize=1)
def archived_visuals():
    return unpack(ROOT / "data/visuals.json")
