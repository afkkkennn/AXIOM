"""Live team forecasts using frozen alpha.6 specification.
Same-day results deliberately excluded, no sports market inputs.
Write only future forecasts to the append-only ledger.
"""
import argparse,datetime as dt,hashlib,io,json,os
from pathlib import Path
from zoneinfo import ZoneInfo
import numpy as np
import pandas as pd
import requests
from scipy.special import expit,logit
from sklearn.linear_model import Ridge,LogisticRegression
from axiom.historical import fetch,normalize,team_features,HASHES,MODELS,REPO,TEAMS,ALIASES,_session,_cache_dir
from axiom.ingest import git_blob_sha
from axiom.simulation import score_draws,summarize_scores
from axiom.ledger import append, append_many
from axiom.adaptive import enriched_features, fit_candidate, predict_candidate, MODEL as SHADOW, CONTROL

ET=ZoneInfo('America/New_York')
UTC=dt.timezone.utc
SCOREBOARD='https://site.api.espn.com/apis/site/v2/sports/basketball/nba/scoreboard'
MODEL='alpha.6-calibrated-live'
def get(url,**kw):
    r=_session().get(url,timeout=(15,90),**kw);r.raise_for_status();return r
def _fetch_current_parquet(kind,y):
    api=f'https://api.github.com/repos/{REPO}'
    ref=get(api+'/git/ref/heads/main').json()['object']['sha']
    fname=f'{kind}_{y}.parquet';path=f'nba/{kind}/parquet/{fname}'
    tree=get(api+f'/git/trees/{ref}:nba/{kind}/parquet').json()
    entry=next(x for x in tree['tree'] if x['path']==fname)
    url=f'https://raw.githubusercontent.com/{REPO}/{ref}/{path}'
    cdir=_cache_dir();cpath=cdir/f'{kind}_{y}_{entry["sha"]}.parquet' if cdir else None
    raw=None
    if cpath and cpath.exists():
        data=cpath.read_bytes()
        if git_blob_sha(data)==entry['sha']:raw=data
    if raw is None:
        raw=get(url).content
        if git_blob_sha(raw)!=entry['sha']:raise ValueError(f'Current {kind} data hash mismatch')
        if cpath:
            try:
                cdir.mkdir(parents=True,exist_ok=True)
                tmp=cpath.with_suffix('.tmp');tmp.write_bytes(raw);tmp.replace(cpath)
            except OSError:pass
    return raw,url,entry['sha']
def current_teams(y,manifest):
    raw,url,sha=_fetch_current_parquet('team_box',y)
    manifest.append(dict(url=url,git_blob=sha,sha256=hashlib.sha256(raw).hexdigest(),retrieved_at_utc=dt.datetime.now(UTC).isoformat()))
    return normalize(pd.read_parquet(io.BytesIO(raw)),y,'team_box')
def schedule(now,hours=36):
    games={}
    for offset in range(3):
        date=(now.astimezone(ET).date()+dt.timedelta(days=offset))
        r=get(SCOREBOARD,params={'dates':date.strftime('%Y%m%d'),'limit':100})
        for e in r.json().get('events',[]):
            c=e['competitions'][0];s=c['status']['type'];tip=dt.datetime.fromisoformat(e['date'].replace('Z','+00:00'))
            if s.get('state')!='pre' or s.get('name')!='STATUS_SCHEDULED' or not now<tip<=now+dt.timedelta(hours=hours):continue
            if e.get('season',{}).get('type',2)!=2:continue
            teams={q['homeAway']:ALIASES.get(q['team']['abbreviation'],q['team']['abbreviation']) for q in c['competitors']}
            if set(teams.values())<=TEAMS and len(set(teams.values()))==2:
                games[str(e['id'])]=dict(game_id='espn:'+str(e['id']),date=pd.Timestamp(tip.astimezone(ET).date()),tipoff=tip,home=teams['home'],away=teams['away'])
    return sorted(games.values(),key=lambda g:g['tipoff'])
def dummy_pair(g,season):
    # Only generates pregames for this date; never append dummy rows to actual history.
    rows=[]
    for home,away,flag in [(g['home'],g['away'],'vs.'),(g['away'],g['home'],'@')]:
        rows.append(dict(Date=g['date'],Season=season,Team=home,Opp=away,**{'Match up':f'{home} {flag} {away}'},Pts=101 if flag=='vs.' else 100,FGM=40,FGA=90,FTM=15,FTA=20,OREB=10,DREB=30,TOV=12,**{'3PM':10}))
    return rows
def train_models(f):
    tr=f[f.season<=2024];va=f[f.season==2025]
    if min(len(tr),len(va))<500:raise ValueError('Historical training data incomplete')
    cols=MODELS['ensemble'];m=Ridge(alpha=100).fit(tr[cols],tr.margin)
    sigma=float(np.sqrt(np.mean((tr.margin-m.predict(tr[cols]))**2)))
    vmargin=m.predict(va[cols]);vp=expit(vmargin/(.6*sigma))
    cal=LogisticRegression().fit(logit(np.clip(vp,1e-6,1-1e-6)).reshape(-1,1),va.margin.gt(0))
    tm=Ridge(alpha=100).fit(tr[['rolling_total']],tr.total)
    res=np.column_stack([va.margin.to_numpy()-vmargin,va.total.to_numpy()-tm.predict(va[['rolling_total']])])
    return m,sigma,cal,tm,res
def main():
    p=argparse.ArgumentParser();p.add_argument('--ledger',default='tracking/predictions.csv');p.add_argument('--out',default='reports/live_forecast');p.add_argument('--record',action='store_true');p.add_argument('--shadow',action='store_true',help='Record separately identified matched alpha.8 research forecasts');a=p.parse_args()
    out=Path(a.out);out.mkdir(parents=True,exist_ok=True);now=dt.datetime.now(UTC);today=pd.Timestamp(now.astimezone(ET).date());season=today.year+(today.month>=7)
    games=schedule(now);manifest=[];published=[];skipped=[]
    if not games:
        (out/'forecasts.json').write_text(json.dumps({'status':'no_upcoming_regular_season_games','generated_at':now.isoformat(),'forecasts':[]},indent=2));print('No eligible games');return
    hist=pd.concat([normalize(fetch(y,'team_box',manifest),y,'team_box') for y in HASHES],ignore_index=True)
    f,_=team_features(hist);m,s,cal,tm,res=train_models(f)
    candidate=fit_candidate(enriched_features(hist)[0]) if a.shadow else None
    current=current_teams(season,manifest);current=current[current.Date<today]
    latest=current.Date.max()
    if pd.isna(latest) or (today-latest).days>3:raise ValueError(f'Current team data stale or missing: {latest}')
    all_actual=pd.concat([hist,current],ignore_index=True)
    existing=pd.read_csv(a.ledger,dtype={'game_id':str}) if Path(a.ledger).exists() else pd.DataFrame(columns=['forecast_id'])
    ids=set(existing.forecast_id)
    for date in sorted(set(g['date'] for g in games)):
        valid=[]
        for g in [x for x in games if x['date']==date]:
            h=current[(current.Team==g['home'])];aw=current[(current.Team==g['away'])]
            if min(len(h),len(aw))<3 or max((today-h.Date.max()).days,(today-aw.Date.max()).days)>8:
                skipped.append({'game_id':g['game_id'],'reason':'insufficient recent team data'});continue
            valid.append(g)
        if not valid:continue
        placeholder=pd.DataFrame([r for g in valid for r in dummy_pair(g,season)])
        raw=pd.concat([all_actual[all_actual.Date<date],placeholder],ignore_index=True)
        f,_=(enriched_features(raw) if a.shadow else team_features(raw))
        x=f[f.date==date].copy()
        if len(x)!=len(valid):raise ValueError('Unexpected pregame feature rows')
        margin=m.predict(x[MODELS['ensemble']]);praw=expit(margin/(.6*s));prob=cal.predict_proba(logit(np.clip(praw,1e-6,1-1e-6)).reshape(-1,1))[:,1];total=tm.predict(x[['rolling_total']])
        sm,st,sp=predict_candidate(candidate,x) if a.shadow else (None,None,None)
        for i,row in enumerate(x.itertuples()):
            g=next(z for z in valid if z['home']==row.home and z['away']==row.away)
            ts=dt.datetime.now(UTC)
            if ts>=g['tipoff']:skipped.append({'game_id':g['game_id'],'reason':'tipoff passed during calculation'});continue
            fid=g['game_id']+':'+MODEL
            notes='Team-only baseline; official injury/lineup data unverified; all same-day scores excluded; may omit recent results'
            record=dict(forecast_id=fid,tipoff_at_utc=g['tipoff'].isoformat(),game_id=g['game_id'],model_version=MODEL,home=row.home,away=row.away,home_probability=float(prob[i]),projected_margin=float(margin[i]),projected_total=float(total[i]),data_as_of_utc=now.isoformat(),notes=notes)
            summary=summarize_scores(score_draws(margin[i],total[i],prob[i],res,seed=42))
            published.append({**record,**summary,'latest_box_score_date':str(latest.date()),'recorded_at_utc':ts.isoformat() if a.record and fid not in ids else None,'already_recorded':fid in ids})
            if a.record and fid not in ids:append(a.ledger,record,ts);ids.add(fid)
            if a.shadow:
                pair=[{**record,'forecast_id':g['game_id']+':'+CONTROL,'model_version':CONTROL,'notes':'Matched alpha.6 control; same inputs and cutoff as alpha.8'},
                      {**record,'forecast_id':g['game_id']+':'+SHADOW,'model_version':SHADOW,'home_probability':float(sp[i]),'projected_margin':float(sm[i]),'projected_total':float(st[i]),'notes':'Experimental alpha.8; recent form, efficiency, pace and recency-weighted fitting; no confirmed injuries'}]
                pair_ids={r['forecast_id'] for r in pair}
                if pair_ids & ids and not pair_ids <= ids:
                    raise ValueError('Incomplete existing shadow pair; investigate without retrospective backfill')
                if a.record and not pair_ids & ids:
                    append_many(a.ledger,pair,ts);ids.update(pair_ids)
                published.extend(pair)
    report={'status':'ok','generated_at_utc':now.isoformat(),'source_manifest':manifest,'forecasts':published,'skipped':skipped,'warning':'No validated injury adjustments. Do not label these high confidence solely from win probability.'}
    (out/'forecasts.json').write_text(json.dumps(report,indent=2));print(json.dumps({'status':'ok','latest_box_score_date':str(latest.date()),'forecasts':published,'skipped':skipped},indent=2))
if __name__=='__main__':main()
