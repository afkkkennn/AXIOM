import pandas as pd
import numpy as np
import pytest
from axiom.rotation_shadow import simulate_rotation
from axiom.prop_calibration import residual_prob,fit_calibration,probabilities,STATS
from axiom.market_live import match_quotes,evaluate

def test_rotation_out_and_conservation():
    baseline={str(i):24. for i in range(10)}
    caps={k:48. for k in baseline}
    impact={k:0. for k in baseline}
    p={k:1. for k in baseline}
    result=simulate_rotation(baseline,caps,impact,{'0':'out'},p,n=30)
    assert result['players']['0']['expected_minutes']==0
    assert sum(v['expected_minutes'] for v in result['players'].values())==pytest.approx(240)
    assert result['infeasible_count']==0

def test_calibration_chronological_and_monotone():
    rng=np.random.default_rng(7)
    def data(start):
        d=pd.DataFrame({'date':pd.date_range(start,periods=100)})
        for s in STATS:
            d[s+'_opponent']=rng.uniform(0,35,100)
            d[s+'_actual']=np.maximum(0,np.rint(d[s+'_opponent']+rng.normal(0,3,100)))
        return d
    a,b=data('2024-01-01'),data('2025-01-01')
    m=fit_calibration(a,b)
    p=list(probabilities(m,'Pts',15).values())
    assert all(0<x<1 for x in p)
    assert all(x>=y for x,y in zip(p,p[1:]))
    with pytest.raises(ValueError):fit_calibration(b,a)

def test_market_rejects_future_quote():
    f=pd.DataFrame([dict(forecast_id='a',game_id='1',model_version='m',home_probability=.6,
        created_at_utc='2026-12-01T21:00:00Z',tipoff_at_utc='2026-12-02T00:00:00Z')])
    q=pd.DataFrame([dict(game_id='1',book='test',source_url='https://example.com',
        observed_at_utc='2026-12-01T20:00:00Z',tipoff_at_utc='2026-12-02T00:00:00Z',
        home_decimal=1.7,away_decimal=2.2)])
    a=pd.DataFrame([dict(game_id='1',home_score=110,away_score=100)])
    assert evaluate(match_quotes(f,q,a))['matched']==1
    q.loc[0,'observed_at_utc']='2026-12-01T22:00:00Z'
    assert match_quotes(f,q,a).empty
    q.loc[0,'observed_at_utc']='2026-12-02T01:00:00Z'
    with pytest.raises(ValueError):match_quotes(f,q,a)
