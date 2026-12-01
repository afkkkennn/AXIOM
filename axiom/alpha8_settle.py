"""Settle only isolated research forecasts against verified ESPN finals."""
import datetime as dt
import json
from pathlib import Path
import pandas as pd
from axiom.live import UTC,get,ALIASES
from axiom.settle import evaluate

OUT=Path('tracking/alpha8')
def main():
    path=OUT/'team_predictions.csv'
    if not path.exists():return
    f=pd.read_csv(path,dtype={'game_id':str})
    dest=OUT/'actual_results.csv'
    cols=['game_id','home_score','away_score','source_url','verified_at_utc']
    a=pd.read_csv(dest,dtype={'game_id':str}) if dest.exists() else pd.DataFrame(columns=cols)
    now=dt.datetime.now(UTC);rows=[]
    for gid,g in f.groupby('game_id'):
        if gid in set(a.game_id) or pd.to_datetime(g.tipoff_at_utc,utc=True).max()>=now:continue
        if not gid.startswith('espn:') or not gid[5:].isdigit():raise ValueError('Invalid event id')
        url='https://site.api.espn.com/apis/site/v2/sports/basketball/nba/summary?event='+gid[5:]
        c=get(url).json()['header']['competitions'][0]
        s=c['status']['type']
        if not s.get('completed') or s.get('name')!='STATUS_FINAL':continue
        teams={v['homeAway']:v for v in c['competitors']}
        if any(not g[k].eq(ALIASES.get(teams[k]['team']['abbreviation'],teams[k]['team']['abbreviation'])).all() for k in ['home','away']):raise ValueError('Final team mismatch')
        h,w=int(teams['home']['score']),int(teams['away']['score'])
        if h==w or min(h,w)<0:raise ValueError('Invalid final')
        rows.append(dict(game_id=gid,home_score=h,away_score=w,source_url=url,verified_at_utc=dt.datetime.now(UTC).isoformat()))
    if rows:
        a=pd.concat([a,pd.DataFrame(rows,columns=cols)],ignore_index=True)
        tmp=dest.with_suffix('.tmp');a.to_csv(tmp,index=False);tmp.replace(dest)
    result=evaluate(f,a)
    (OUT/'team_performance.json').write_text(json.dumps(result,indent=2)+'\n')
if __name__=='__main__':main()
