import numpy as np
import pandas as pd
import pytest
from axiom.adaptive import enriched_features, fit_candidate, predict_candidate, MARGIN_COLS, TOTAL_COLS, CONTROL, MODEL
from axiom.settle import paired_adaptive_metrics

def raw_games():
    rows=[]
    for i in range(8):
        for home,away,hp,ap in [('BOS','NYK',110+i,100),('LAL','GSW',115,102+i)]:
            for t,o,pts,venue in [(home,away,hp,'vs.'),(away,home,ap,'@')]:
                rows.append({'Date':pd.Timestamp('2025-10-21')+pd.Timedelta(days=i),
                    'Season':2026,'Team':t,'Match up':f'{t} {venue} {o}',
                    'Pts':pts,'FGM':40,'FGA':85,'3PM':10,'FTM':15,'FTA':20,
                    'OREB':10,'DREB':30,'TOV':12})
    return pd.DataFrame(rows)

def test_pregame_features_ignore_target_and_future_outcomes():
    raw=raw_games()
    cutoff=pd.Timestamp('2025-10-25')
    base,_=enriched_features(raw)
    altered=raw.copy()
    altered.loc[(altered.Date>=cutoff)&altered['Match up'].str.contains('vs.',regex=False),'Pts']+=30
    changed,_=enriched_features(altered)
    cols=list(dict.fromkeys(MARGIN_COLS+TOTAL_COLS))
    pd.testing.assert_frame_equal(base.loc[base.date<=cutoff,cols],changed.loc[changed.date<=cutoff,cols])

def test_fit_and_prediction_finite():
    rng=np.random.default_rng(12)
    cols=list(dict.fromkeys(MARGIN_COLS+TOTAL_COLS))
    f=pd.DataFrame(rng.normal(size=(600,len(cols))),columns=cols)
    f['season']=np.repeat([2024,2025,2026],200)
    f['margin']=5*f.net+rng.normal(size=len(f))*8
    f['total']=225+3*f.expected_pace+rng.normal(size=len(f))*8
    m,t,p=predict_candidate(fit_candidate(f),f.tail(10))
    assert np.isfinite(m).all() and np.isfinite(t).all()
    assert ((p>0)&(p<1)).all()

def test_matched_metrics_and_cutoff_guard():
    rows=[]
    for version,p in [(CONTROL,.6),(MODEL,.8)]:
        rows.append(dict(game_id='1',model_version=version,home_probability=p,
                         home_score=110,away_score=100,projected_margin=8,
                         projected_total=210,tipoff_at_utc='2026-12-02T00:00:00Z',
                         data_as_of_utc='2026-12-01T22:00:00Z'))
    f=pd.DataFrame(rows)
    result=paired_adaptive_metrics(f)
    assert result['matched_games']==1
    assert result['delta_log_loss_challenger_minus_control']<0
    assert paired_adaptive_metrics(f.iloc[:1])['matched_games']==0
    f.loc[1,'data_as_of_utc']='2026-12-01T23:00:00Z'
    with pytest.raises(ValueError,match='cutoffs'):
        paired_adaptive_metrics(f)
