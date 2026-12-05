"""Timestamped paired moneyline benchmark; no invented odds or provider assumptions."""
import numpy as np
import pandas as pd
from sklearn.metrics import brier_score_loss,log_loss
REQUIRED=['game_id','book','source_url','observed_at_utc','tipoff_at_utc','home_decimal','away_decimal']

def match_quotes(forecasts,quotes,actual,max_age_hours=6):
    q=quotes.copy();f=forecasts.copy()
    if not set(REQUIRED)<=set(q):raise ValueError('Missing quote provenance')
    if q[REQUIRED].isna().any().any():raise ValueError('Incomplete quote provenance')
    if not q.source_url.astype(str).str.startswith('https://').all():raise ValueError('Source URL required')
    for key in ['observed_at_utc','tipoff_at_utc']:
        if not q[key].astype(str).str.contains(r'(Z|[+-]\d\d:\d\d)$',regex=True).all():raise ValueError('Timezone required')
        q[key]=pd.to_datetime(q[key],utc=True)
    if (q.observed_at_utc>=q.tipoff_at_utc).any():raise ValueError('Late quote')
    odds=q[['home_decimal','away_decimal']].to_numpy(float)
    if not np.isfinite(odds).all() or (odds<=1).any():raise ValueError('Invalid paired odds')
    q['market_probability']=(1/odds[:,0])/(1/odds[:,0]+1/odds[:,1])
    f['created_at_utc']=pd.to_datetime(f.created_at_utc,utc=True)
    f['tipoff_at_utc']=pd.to_datetime(f.tipoff_at_utc,utc=True)
    if (f.created_at_utc>=f.tipoff_at_utc).any():raise ValueError('Late forecast')
    m=f.merge(q,on=['game_id','tipoff_at_utc'])
    age=(m.created_at_utc-m.observed_at_utc).dt.total_seconds()/3600
    m=m[(age>=0)&(age<=max_age_hours)]
    m=m.sort_values('observed_at_utc').drop_duplicates(['forecast_id','book'],keep='last')
    return m.merge(actual,on='game_id',validate='many_to_one')

def evaluate(m):
    result={}
    for (version,book),g in m.groupby(['model_version','book']):
        y=g.home_score.gt(g.away_score).astype(int)
        def score(p):
            p=np.clip(np.asarray(p,float),1e-6,1-1e-6)
            return {'accuracy':float(((p>=.5)==y).mean()),'brier':float(brier_score_loss(y,p)),
                    'log_loss':float(log_loss(y,p,labels=[0,1]))}
        result[f'{version}:{book}']={'n':len(g),'model':score(g.home_probability),'market':score(g.market_probability)}
    return {'matched':len(m),'by_model_book':result,'warning':'Same-cutoff supplied quotes only; no closing-line or profitability claim'}

def main():
    import argparse,json
    from pathlib import Path
    p=argparse.ArgumentParser();p.add_argument('--quotes',required=True);p.add_argument('--forecasts',required=True);p.add_argument('--actual',required=True);p.add_argument('--out',required=True);a=p.parse_args()
    read=lambda path:pd.read_csv(path,dtype={'game_id':str})
    result=evaluate(match_quotes(read(a.forecasts),read(a.quotes),read(a.actual)))
    Path(a.out).write_text(json.dumps(result,indent=2)+'\n')
if __name__=='__main__':main()
