"""Evaluate pre-forecast, paired provider snapshots without changing frozen models."""
import json
from pathlib import Path
import numpy as np
import pandas as pd
from sklearn.metrics import brier_score_loss,log_loss
from axiom.odds_provider import name_key
OUT=Path('tracking/alpha8')

def eligible(quotes):
    q=quotes.copy()
    for col in ['observed_at_utc','provider_updated_at_utc','tipoff_at_utc']:
        if not q[col].astype(str).str.contains(r'(Z|[+-]\d\d:\d\d)$',regex=True).all():raise ValueError('Quote timestamps must be timezone aware')
        q[col]=pd.to_datetime(q[col],utc=True,errors='raise')
    prices=q[['price_a','price_b']].to_numpy(float)
    if not np.isfinite(prices).all() or (prices<=1).any():raise ValueError('Invalid quote prices')
    if not q.source_url.astype(str).str.startswith('https://').all():raise ValueError('Missing source provenance')
    if not np.isfinite(q.line.to_numpy(float)).all():raise ValueError('Invalid market line')
    mask=(q.provider_updated_at_utc<=q.observed_at_utc)&(q.observed_at_utc<q.tipoff_at_utc)&(q.observed_at_utc-q.provider_updated_at_utc<=pd.Timedelta(hours=6))
    q=q[mask].copy()
    q['market_probability']=(1/q.price_a)/(1/q.price_a+1/q.price_b)
    return q

def match(f,q,keys,unique):
    f=f.copy()
    for col in ['created_at_utc','tipoff_at_utc']:
        if not f[col].astype(str).str.contains(r'(Z|[+-]\d\d:\d\d)$',regex=True).all():raise ValueError('Forecast timestamps must be timezone aware')
        f[col]=pd.to_datetime(f[col],utc=True,errors='raise')
    if (f.created_at_utc>=f.tipoff_at_utc).any():raise ValueError('Late forecasts')
    m=f.merge(q,on=keys+['tipoff_at_utc'])
    age=m.created_at_utc-m.observed_at_utc
    m=m[(age>=pd.Timedelta(0))&(age<=pd.Timedelta(hours=6))]
    return m.sort_values('observed_at_utc').drop_duplicates(unique,keep='last')

def summarize(g,probability=False):
    settled=g[g.outcome!=0].copy()
    model=settled[settled.model_direction!=0]
    market=settled[settled.market_probability!=.5]
    both=settled[(settled.market_probability!=.5)&(settled.model_direction!=0)]
    result={'matched':len(g),'unique_games':int(g.game_id.nunique()),'pushes':int(g.outcome.eq(0).sum()),
            'model_directional_n':len(model),'market_directional_n':len(market),
            'model_ties':int(settled.model_direction.eq(0).sum()),'market_ties':int(settled.market_probability.eq(.5).sum()),
            'same_directional_sample_n':len(both),
            'model_accuracy':float((both.model_direction==both.outcome).mean()) if len(both) else None,
            'market_accuracy':float((np.sign(both.market_probability-.5)==both.outcome).mean()) if len(both) else None}
    if probability and len(settled):
        y=settled.outcome.gt(0).astype(int)
        for label,col in [('model','model_probability'),('market','market_probability')]:
            p=settled[col].to_numpy(float)
            if not np.isfinite(p).all() or not ((p>0)&(p<1)).all():raise ValueError('Invalid probability')
            result[label+'_brier']=float(brier_score_loss(y,p))
            result[label+'_log_loss']=float(log_loss(y,p,labels=[0,1]))
    return result

def team_benchmark(f,q,a):
    q=q[q.market.isin(['h2h','spreads','totals'])].copy()
    if q.empty:return {}
    m=match(f,q,['game_id'],['forecast_id','book','market','line'])
    m=m.merge(a,on='game_id',validate='many_to_one')
    out={}
    for (v,b,k),g in m.groupby(['model_version','book','market']):
        g=g.copy()
        if k=='h2h':
            g['outcome']=np.sign(g.home_score-g.away_score)
            g['model_probability']=g.home_probability
            g['model_direction']=np.sign(g.home_probability-.5)
        elif k=='spreads':
            g['outcome']=np.sign(g.home_score-g.away_score+g.line)
            g['model_direction']=np.sign(g.projected_margin+g.line)
        else:
            g['outcome']=np.sign(g.home_score+g.away_score-g.line)
            g['model_direction']=np.sign(g.projected_total-g.line)
        stats=summarize(g,k=='h2h')
        if k!='h2h':
            actual=g.home_score-g.away_score if k=='spreads' else g.home_score+g.away_score
            pred=g.projected_margin if k=='spreads' else g.projected_total
            market_line=-g.line if k=='spreads' else g.line
            stats.update(model_mae=float((pred-actual).abs().mean()),market_line_mae=float((market_line-actual).abs().mean()),
                         note='Directional and point-error comparison only; no calibrated spread/total probability.')
        out[f'{v}:{b}:{k}']=stats
    return out

def prop_benchmark(f,q,a):
    q=q[q.market.str.startswith('player_')].copy()
    if q.empty or 'player_name' not in f:return {}
    f=f.dropna(subset=['player_name']).copy();f['player_key']=f.player_name.map(name_key)
    # Exact threshold only; no interpolating untrained probabilities. Exclude name collisions.
    identities=f[['game_id','player_key','player_id']].drop_duplicates()
    collisions=identities[identities.duplicated(['game_id','player_key'],keep=False)][['game_id','player_key']].drop_duplicates()
    if len(collisions):
        f=f.merge(collisions.assign(ambiguous=True),on=['game_id','player_key'],how='left')
        f=f[f.ambiguous.isna()].drop(columns='ambiguous')
    q=q[np.isclose(q.line%1,.5)].copy();q['threshold']=np.ceil(q.line).astype(int)
    m=match(f,q,['game_id','player_key','stat','threshold'],['game_id','player_id','stat','threshold','book','model_version'])
    m=m.merge(a,on=['game_id','player_id','stat'],validate='many_to_one')
    out={}
    for (v,b,k),g in m.groupby(['model_version','book','stat']):
        g=g.copy();g['outcome']=np.where(g.actual>=g.threshold,1,-1)
        g['model_probability']=g.probability;g['model_direction']=np.sign(g.probability-.5)
        out[f'{v}:{b}:{k}']=summarize(g,True)
    return out

def main():
    dest=OUT/'market_benchmarks.json'
    result={'status':'no_quotes','team':{},'player':{},'warning':'Matched pre-forecast quotes only; player probabilities conditional on observed appearance. No staking or profitability evaluation.'}
    read=lambda p:pd.read_csv(OUT/p,dtype={'game_id':str,'player_id':str})
    if (OUT/'market_snapshots.csv').exists():
        q=eligible(read('market_snapshots.csv'))
        result['status']='quotes_available';result['eligible_quote_rows']=len(q)
        if all((OUT/p).exists() for p in ['team_predictions.csv','actual_results.csv']):
            result['team']=team_benchmark(read('team_predictions.csv'),q,read('actual_results.csv'))
        if all((OUT/p).exists() for p in ['props.csv','prop_outcomes.csv']):
            result['player']=prop_benchmark(read('props.csv'),q,read('prop_outcomes.csv'))
    dest.write_text(json.dumps(result,indent=2)+'\n');print(json.dumps(result))
if __name__=='__main__':main()
