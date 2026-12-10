"""Separate Alpha.8 prospective player runner. No writes to production ledgers."""
import datetime as dt
import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import pandas as pd
import requests
from axiom.live import schedule,get,ET,UTC
from axiom.live_players import current_boxes,roster_players,ROSTER,ESPN_ABBR,key,conditional_projection,STATS
from axiom.historical import fetch,normalize,player_benchmark
from axiom.official_injuries import source,index_reports,snapshot
from axiom.rotation_shadow import rotation_inputs,simulate_rotation,STATUS_PROB
from axiom.prop_calibration import fit_calibration,probabilities,evaluate
from axiom.live_injury_report import collect as collect_official, save as save_official, player_key, name_key

OUT=Path('tracking/alpha8')
def append_rows(path,rows,keys):
    if not rows:return
    d=pd.DataFrame(rows)
    if path.exists():
        old=pd.read_csv(path,dtype={'game_id':str,'player_id':str})
        d=pd.concat([old,d],ignore_index=True).drop_duplicates(keys,keep='first')
    tmp=path.with_suffix('.tmp');d.to_csv(tmp,index=False);tmp.replace(path)

def run():
    OUT.mkdir(parents=True,exist_ok=True)
    now=dt.datetime.now(UTC);today=pd.Timestamp(now.astimezone(ET).date());season=today.year+int(today.month>=7)
    games=schedule(now);manifest=[];skips=[];props=[];rotations=[]
    current,src=current_boxes(season)
    # Settlement uses current published boxes. Forecasts use prior dates only.
    actual=current.copy()
    if (OUT/'props.csv').exists():
        f=pd.read_csv(OUT/'props.csv',dtype={'game_id':str,'player_id':str})
        a=actual.assign(game_id='espn:'+actual.game_id.map(key),player_id=actual['Player ID'].map(key))
        a['PRA']=a.Pts+a.REB+a.AST
        a=a.melt(id_vars=['game_id','player_id','Team'],value_vars=STATS+['PRA'],var_name='stat',value_name='actual')
        m=f.merge(a,on=['game_id','player_id','stat'],validate='many_to_one')
        confirmed=OUT/'actual_results.csv'
        final_ids=set(pd.read_csv(confirmed,dtype={'game_id':str}).game_id) if confirmed.exists() else set()
        m=m[m.team.eq(m.Team)&m.game_id.isin(final_ids)]
        if len(m):append_rows(OUT/'prop_outcomes.csv',m[['game_id','player_id','stat','actual']].drop_duplicates().to_dict('records'),['game_id','player_id','stat'])
        (OUT/'prop_performance.json').write_text(json.dumps(evaluate(m),indent=2)+'\n')
    if (OUT/'rotations.csv').exists():
        f=pd.read_csv(OUT/'rotations.csv',dtype={'game_id':str,'player_id':str})
        confirmed=OUT/'actual_results.csv'
        final_ids=set(pd.read_csv(confirmed,dtype={'game_id':str}).game_id) if confirmed.exists() else set()
        a=actual.assign(game_id='espn:'+actual.game_id.map(key),player_id=actual['Player ID'].map(key))
        m=f.merge(a[['game_id','player_id','Team','Min']],on=['game_id','player_id'],validate='many_to_one')
        m=m[m.team.eq(m.Team)&m.game_id.isin(final_ids)]
        observed=m[m.conditional_minutes.notna()]
        perf={'registered':len(f),'observed_appearances':len(m),'conditional_minutes_mae':float((observed.conditional_minutes-observed.Min).abs().mean()) if len(observed) else None,
              'conditional_sample':len(observed),'warning':'Unobserved rows are not confirmed DNP; cannot score unconditional availability yet'}
        (OUT/'rotation_performance.json').write_text(json.dumps(perf,indent=2)+'\n')
    current=current[current.Date<today]
    if not games:return
    if current.empty or (today-current.Date.max()).days>3:raise ValueError('Stale player boxes')
    old=pd.concat([normalize(fetch(y,'player_box',manifest),y,'player_box') for y in [2024,2025,2026]],ignore_index=True)
    # Same frozen appearance-conditional model; 2025 residual pool, 2026 calibration.
    ref=old[old.Season<=2025].copy()
    ref.loc[ref.Season==2025,'Season']=2026
    _,reference=player_benchmark(ref)
    _,calibration=player_benchmark(old)
    models=fit_calibration(reference,calibration)
    hist=pd.concat([old,current],ignore_index=True).sort_values('Date')
    hist['pid']=hist['Player ID'].map(key)
    h={p:g[['Min',*STATS]].to_numpy(float)[-30:] for p,g in hist.groupby('pid')}
    o={t:g[['Min',*STATS]].to_numpy(float)[-200:] for t,g in hist.groupby('Opp')}
    league=hist[['Min',*STATS]].to_numpy(float)[-3000:]
    rosters={}
    teams=sorted({g[k] for g in games for k in ('home','away')})
    def _load_roster(team):
        try:
            rr=get(ROSTER.format(team=ESPN_ABBR.get(team,team).lower()))
            return team,roster_players(rr.json())
        except (requests.RequestException,ValueError,KeyError):
            return team,{}
    if teams:
        with ThreadPoolExecutor(max_workers=min(8,len(teams))) as tp:
            rosters=dict(tp.map(_load_roster,teams))
    report=collect_official(games,rosters,dt.datetime.now(UTC))
    save_official(report)
    coverage={(r['game_id'],r['team']):r for r in report['coverage']}
    official_rows={}
    for r in report['records']:
        official_rows.setdefault((r['game_id'],r['team']),[]).append(r)
    idx={}
    if report['status']!='captured':
        try:
            raw=source(season,'injury_report',manifest,dynamic=True);idx=index_reports(raw)
        except (requests.RequestException,ValueError,KeyError) as e:
            skips.append({'reason':'Injury archive unavailable: '+type(e).__name__})
    recent_window=current[current.Date>=today-pd.Timedelta(days=21)]
    latest_team=hist.drop_duplicates('pid',keep='last').set_index('pid').Team.to_dict()
    eligible_by_team={t:set(grp['Player ID'].map(key)) for t,grp in recent_window.groupby('Team')}
    for g in games:
        for team,opp in [(g['home'],g['away']),(g['away'],g['home'])]:
            roster=rosters[team];statuses={};report_at=None;unmatched=0;fresh=False
            pair=(g['game_id'],team);cov=coverage.get(pair)
            if cov and cov['submission']=='submitted':
                report_at=pd.Timestamp(cov['report_at_utc'])
                fresh=pd.Timestamp(dt.datetime.now(UTC))-report_at<=pd.Timedelta(hours=8)
                for r in official_rows.get(pair,[]):
                    if r['player_id'] is not None:statuses[r['player_id']]=r['status']
                    else:unmatched+=1
            elif report['status']!='captured':
                cutoff=pd.Timestamp(dt.datetime.now(UTC))
                snap=snapshot(idx,g['date'],g['home'],g['away'],team,cutoff)
                if snap is not None and cutoff-snap.report.max()<=pd.Timedelta(hours=8):
                    report_at=snap.report.max();fresh=True
                    names={}
                    for pid,n in roster.items():names.setdefault(name_key(n),[]).append(pid)
                    for r in snap.dropna(subset=['report_player_name','current_status']).itertuples():
                        st=str(r.current_status).lower()
                        if st not in STATUS_PROB:continue
                        hits=names.get(player_key(str(r.report_player_name)),[])
                        if len(hits)==1:statuses[hits[0]]=st
                        else:unmatched+=1
            if not fresh:
                statuses={}
                skips.append({'game_id':g['game_id'],'team':team,'reason':'No fresh submitted report; no injury adjustment'})
            # Unknown player identities cannot silently become healthy.
            if fresh and unmatched:
                skips.append({'game_id':g['game_id'],'team':team,'reason':'Unmatched report identities','count':unmatched})
            if fresh and not unmatched:
                try:
                    b,c,i,ap=rotation_inputs(current,roster,team,today)
                    known={p:s for p,s in statuses.items() if p in b}
                    if set(statuses)-set(b):raise ValueError('Unmatched reported player')
                    scenario=simulate_rotation(b,c,i,known,ap)
                    ts=dt.datetime.now(UTC)
                    if ts<g['tipoff']:
                        for pid,values in scenario['players'].items():
                            rotations.append(dict(game_id=g['game_id'],player_id=pid,team=team,
                                created_at_utc=ts.isoformat(),tipoff_at_utc=g['tipoff'].isoformat(),
                                report_at_utc=report_at.isoformat(),**values,
                                team_margin_proxy=scenario['margin_proxy_mean'],infeasible_count=scenario['infeasible_count']))
                except ValueError as e:skips.append({'game_id':g['game_id'],'team':team,'reason':str(e)})
            eligible={p for p in eligible_by_team.get(team,set()) if latest_team.get(p)==team}
            for pid in set(roster)&eligible&set(h):
                if len(h[pid])<5 or statuses.get(pid)=='out':continue
                mi,pr=conditional_projection(h[pid],o.get(opp,[]),league)
                ts=dt.datetime.now(UTC)
                if ts>=g['tipoff']:continue
                for stat,mean in zip(STATS+['PRA'],list(pr)+[pr[:3].sum()]):
                    for threshold,prob in probabilities(models,stat,float(mean)).items():
                        props.append(dict(game_id=g['game_id'],player_id=pid,player_name=roster[pid],team=team,stat=stat,
                            threshold=threshold,probability=prob,conditional_mean=float(mean),expected_minutes=mi,
                            status=statuses.get(pid,'UNVERIFIED'),created_at_utc=ts.isoformat(),
                            tipoff_at_utc=g['tipoff'].isoformat(),model_version='alpha.8-conditional-calibration'))
    append_rows(OUT/'props.csv',props,['game_id','player_id','stat','threshold'])
    append_rows(OUT/'rotations.csv',rotations,['game_id','player_id','team'])
    (OUT/'player_run.json').write_text(json.dumps({'props_generated':len(props),'rotations_generated':len(rotations),
        'skips':skips,'source':src,'manifest':manifest,'warning':'Conditional props; rotation proxy not added to champion'},indent=2)+'\n')
if __name__=='__main__':run()
