"""Settle appearance-conditional player forecasts using published current player boxes.
Absent rows are explicitly not observed, not zero-point predictions.
"""
import datetime as dt,json
from pathlib import Path
import numpy as np
import pandas as pd
from axiom.live_players import current_boxes,key,STATS
from axiom.live import current_teams,ET,UTC
def confirmed_team_games(teams):
    confirmed=set()
    for game_id,rows in teams.groupby('game_id'):
        if len(rows)!=2 or rows.Team.nunique()!=2:continue
        teams_in_game=set(rows.Team)
        if any(row.Opp not in teams_in_game-{row.Team} for row in rows.itertuples()):continue
        if rows.Pts.isna().any() or (rows.Pts<=0).any():continue
        confirmed.add('espn:'+key(game_id))
    return confirmed

def evaluate(f,a,confirmed_games):
    f=f.copy();a=a.copy();a['player_id']=a['Player ID'].map(key);a['game_id']='espn:'+a['game_id'].map(key)
    if f.forecast_id.duplicated().any() or a.duplicated(['game_id','player_id']).any():raise ValueError('Duplicate forecasts/actual appearances')
    if f.empty:return dict(registered=0,observed_appearances=0,pending_game=0,not_observed_confirmed=0,unavailable_or_unsettled=0,not_observed=0,pending=0,by_stat={})
    if (pd.to_datetime(f.created_at_utc,utc=True)>=pd.to_datetime(f.tipoff_at_utc,utc=True)).any():raise ValueError('Late forecast')
    a=a[['game_id','player_id','Team',*STATS]].rename(columns={'Team':'actual_team',**{k:k+'_actual' for k in STATS}})
    m=f.merge(a,on=['game_id','player_id'],how='left',validate='many_to_one')
    final=m.game_id.isin(confirmed_games)
    observed=final&m.actual_team.eq(m.team)
    box_teams=a.groupby('game_id').actual_team.agg(lambda x:set(x.dropna()))
    has_two_team_boxes=m.apply(lambda row:row.game_id in box_teams and {row.team,row.opponent}.issubset(box_teams[row.game_id]),axis=1)
    roster_evidence=m.player_id.notna()&m.team.notna()&m.opponent.notna()
    not_observed_confirmed=final&m.actual_team.isna()&has_two_team_boxes&roster_evidence
    pending=~final
    unavailable=~(observed|not_observed_confirmed|pending)
    m['PRA_actual']=m[['Pts_actual','REB_actual','AST_actual']].sum(axis=1,min_count=3)
    obs=m[observed];metrics={}
    if len(obs):
        for k in STATS+['PRA']:
            metrics[k]=dict(mae=float(np.abs(obs[k+'_mean']-obs[k+'_actual']).mean()),interval_coverage=float(obs[k+'_actual'].between(obs[k+'_p10'],obs[k+'_p90']).mean()))
    counts=dict(observed_appearances=int(observed.sum()),pending_game=int(pending.sum()),not_observed_confirmed=int(not_observed_confirmed.sum()),unavailable_or_unsettled=int(unavailable.sum()))
    return dict(registered=len(f),**counts,not_observed=counts['not_observed_confirmed']+counts['unavailable_or_unsettled'],pending=counts['pending_game'],by_stat=metrics,note='Not observed is confirmed only when the forecast provides pregame roster evidence, both final team results, and player-box rows for both teams; otherwise it is unavailable or unsettled.')
def main():
    path=Path('tracking/player_predictions.csv');f=pd.read_csv(path,dtype={'game_id':str,'player_id':str});out=Path('reports/live_players');out.mkdir(parents=True,exist_ok=True)
    today=pd.Timestamp(dt.datetime.now(UTC).astimezone(ET).date());season=today.year+(today.month>=7)
    p,src=current_boxes(season);t=current_teams(season,[]);ids=confirmed_team_games(t);m=evaluate(f,p,ids);m['player_data_source']=src
    Path('tracking/player_performance.json').write_text(json.dumps(m,indent=2)+'\n');print(json.dumps(m,indent=2))
if __name__=='__main__':main()
