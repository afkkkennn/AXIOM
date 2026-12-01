import pandas as pd
import pytest
from axiom.odds_provider import parse,match_event
from axiom.market_benchmarks import eligible,team_benchmark,prop_benchmark

def fixture():
    tip=pd.Timestamp('2026-12-03T00:00:00Z')
    g={'game_id':'espn:1','home':'BOS','away':'NYK','tipoff':tip}
    event={'id':'abc','home_team':'Boston Celtics','away_team':'New York Knicks','commence_time':tip.isoformat(),
           'bookmakers':[{'key':'fixture','last_update':'2026-12-02T20:00:00Z','markets':[
           {'key':'h2h','outcomes':[{'name':'Boston Celtics','price':1.5},{'name':'New York Knicks','price':2.6}]},
           {'key':'spreads','outcomes':[{'name':'Boston Celtics','price':1.9,'point':-4.5},{'name':'New York Knicks','price':1.95,'point':4.5}]},
           {'key':'totals','outcomes':[{'name':'Over','price':1.9,'point':220},{'name':'Under','price':1.95,'point':220}]},
           {'key':'player_points','outcomes':[{'name':'Over','description':'Test Player','price':1.9,'point':19.5},{'name':'Under','description':'Test Player','price':1.95,'point':19.5}]}]}]}
    rows=parse(event,g,pd.Timestamp('2026-12-02T21:00:00Z'),'https://example.com/odds')
    return g,event,eligible(pd.DataFrame(rows))

def test_provider_and_team_outcomes():
    g,e,q=fixture()
    assert len(q)==4
    assert q[q.market=='spreads'].line.iloc[0]==-4.5
    assert match_event(e,[g])==g
    f=pd.DataFrame([{'forecast_id':'f','game_id':'espn:1','model_version':'frozen','created_at_utc':'2026-12-02T22:00:00Z',
                     'tipoff_at_utc':g['tipoff'].isoformat(),'home_probability':.7,'projected_margin':8,'projected_total':225}])
    a=pd.DataFrame([{'game_id':'espn:1','home_score':114,'away_score':106}])
    result=team_benchmark(f,q,a)
    assert result['frozen:fixture:spreads']['model_accuracy']==1
    assert result['frozen:fixture:totals']['pushes']==1
    assert result['frozen:fixture:h2h']['model_brier']==pytest.approx(.09)
    f['created_at_utc']='2026-12-02T20:30:00Z'
    assert not team_benchmark(f,q,a)

def test_exact_prop_only():
    g,e,q=fixture()
    f=pd.DataFrame([{'game_id':'espn:1','player_id':'10','player_name':'Test Player','stat':'Pts','threshold':20,
                     'probability':.7,'model_version':'frozen','created_at_utc':'2026-12-02T22:00:00Z','tipoff_at_utc':g['tipoff'].isoformat()}])
    a=pd.DataFrame([{'game_id':'espn:1','player_id':'10','stat':'Pts','actual':22}])
    assert prop_benchmark(f,q,a)['frozen:fixture:Pts']['matched']==1
    f['threshold']=21
    assert not prop_benchmark(f,q,a)

def test_incomplete_or_late_quote():
    g,e,q=fixture()
    e['bookmakers'][0]['markets'][1]['outcomes'][1]['point']=5.5
    rows=parse(e,g,pd.Timestamp('2026-12-02T21:00:00Z'),'https://example.com/odds')
    assert 'spreads' not in {r['market'] for r in rows}
    assert not parse(e,g,g['tipoff'],'https://example.com/odds')
