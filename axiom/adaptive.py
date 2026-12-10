"""Alpha.8 research challenger. Frozen before prospective evaluation.
The previous 2026 holdout is used for calibration, not claimed as new test data.
"""
from collections import defaultdict, deque
from itertools import groupby
import numpy as np
import pandas as pd
from sklearn.linear_model import Ridge, LogisticRegression
from sklearn.preprocessing import StandardScaler
from sklearn.pipeline import make_pipeline
from scipy.special import expit
from axiom.team import pair_games
from axiom.historical import team_features, MODELS

MODEL = 'alpha.8-adaptive-shadow'
CONTROL = 'alpha.8-matched-control'
MARGIN_COLS = MODELS['ensemble'] + ['recent_net', 'efficiency_matchup', 'venue_form']
TOTAL_COLS = ['rolling_total', 'expected_pace', 'combined_efficiency', 'combined_rest']
PRIOR = np.array([114., 114., 100.])

def game_vector(team, opponent):
    def possessions(t):
        return t.FGA + .44*t.FTA - t.OREB + t.TOV
    pace = (possessions(team)+possessions(opponent))/2
    if not np.isfinite(pace) or pace <= 0:
        raise ValueError('Invalid estimated possessions')
    return np.array([100*team.Pts/pace, 100*opponent.Pts/pace, pace])

def weighted(history, decay=.90, strength=5.):
    if not history:
        return PRIOR.copy()
    a = np.asarray(history)
    w = decay**np.arange(len(a)-1,-1,-1)
    return (w@a + strength*PRIOR)/(w.sum()+strength)

def enriched_features(raw):
    base, rejected = team_features(raw)
    games, _ = pair_games(raw)
    history = defaultdict(lambda: deque(maxlen=25))
    venue = defaultdict(lambda: deque(maxlen=12))
    last = {}
    rows = []
    season = None
    for date, group in groupby(games, key=lambda g:g[0]):
        day = list(group)
        sy = int(day[0][3].Season)
        if sy != season:
            if season is not None:
                for key in list(history):
                    history[key] = deque(list(history[key])[-5:], maxlen=25)
                venue.clear()
            season = sy
        pending = []
        for _, home, away, h, a in day:
            hh, aa = weighted(history[home]), weighted(history[away])
            hs = weighted(list(history[home])[-6:], .88, 3.)
            ass = weighted(list(history[away])[-6:], .88, 3.)
            hv, av = weighted(venue[(home,True)]), weighted(venue[(away,False)])
            home_net, away_net = hh[0]-hh[1], aa[0]-aa[1]
            # Both teams' recent offense and opposing defense determine scoring.
            home_eff = (hh[0]+aa[1])/2
            away_eff = (aa[0]+hh[1])/2
            rest_h = min(7,(date-last[home]).days) if home in last else 7
            rest_a = min(7,(date-last[away]).days) if away in last else 7
            rows.append(dict(date=date,home=home,away=away,
                recent_net=(hs[0]-hs[1])-(ass[0]-ass[1])-home_net+away_net,
                efficiency_matchup=home_eff-away_eff,
                venue_form=(hv[0]-hv[1])-(av[0]-av[1])-home_net+away_net,
                expected_pace=(hh[2]+aa[2])/2,
                combined_efficiency=home_eff+away_eff,
                combined_rest=rest_h+rest_a))
            pending.append((home,away,game_vector(h,a),game_vector(a,h)))
        # All same-date features are frozen before updating any outcomes.
        for h,a,hv,av in pending:
            history[h].append(hv); history[a].append(av)
            venue[(h,True)].append(hv); venue[(a,False)].append(av)
            last[h]=last[a]=date
    out=base.merge(pd.DataFrame(rows),on=['date','home','away'],validate='one_to_one')
    if len(out)!=len(base):
        raise ValueError('Feature alignment failed')
    return out, rejected

def fit_candidate(f, calibration_season=2026):
    train=f[f.season<calibration_season].copy()
    cal=f[f.season==calibration_season].copy()
    if min(len(train),len(cal))<100 or cal.margin.gt(0).nunique()!=2:
        raise ValueError('Insufficient chronological training/calibration')
    # Recency half-life two seasons, fixed before future outcomes.
    weights=2.**(-(calibration_season-1-train.season.to_numpy())/2.)
    def regression(cols, target):
        return make_pipeline(StandardScaler(),Ridge(alpha=100)).fit(
            train[cols],train[target],ridge__sample_weight=weights)
    margin=regression(MARGIN_COLS,'margin')
    total=regression(TOTAL_COLS,'total')
    cp=margin.predict(cal[MARGIN_COLS])
    calibrator=LogisticRegression(C=1.).fit(cp.reshape(-1,1),cal.margin.gt(0))
    return margin,total,calibrator

def predict_candidate(models, x):
    margin_model,total_model,cal=models
    m=margin_model.predict(x[MARGIN_COLS])
    t=total_model.predict(x[TOTAL_COLS])
    p=np.clip(cal.predict_proba(m.reshape(-1,1))[:,1],1e-6,1-1e-6)
    return m,t,p
