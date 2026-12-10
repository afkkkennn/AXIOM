import datetime as dt
import multiprocessing
from concurrent.futures import ThreadPoolExecutor

import pandas as pd
import pytest

from axiom import injury_archive, race_to_10
from axiom.ledger import FIELDS as LEDGER_FIELDS, append, append_many, read_rows
from axiom.live import require_fresh, schedule
from axiom.live_players import FIELDS as PLAYER_FIELDS
from axiom.player_settle import confirmed_team_games, evaluate

UTC=dt.timezone.utc

def _forecast(forecast_id,now,fields=LEDGER_FIELDS):
    row={key:'' for key in fields}
    row.update(forecast_id=forecast_id,tipoff_at_utc=(now+dt.timedelta(hours=2)).isoformat(),
               data_as_of_utc=(now-dt.timedelta(hours=1)).isoformat())
    if 'home_probability' in row:row['home_probability']=.6
    return row

def _process_append(args):
    path,forecast_id,now=args
    append(path,_forecast(forecast_id,now),now)

def test_race_as_of_default_and_override(monkeypatch):
    fixed=dt.datetime(2026,12,10,12,tzinfo=UTC)
    class FrozenDateTime(dt.datetime):
        @classmethod
        def now(cls,tz=None):return fixed.astimezone(tz) if tz else fixed.replace(tzinfo=None)
    monkeypatch.setattr(race_to_10.dt,'datetime',FrozenDateTime)
    assert race_to_10.parse_as_of() == fixed
    explicit='2026-11-22T13:29:00+00:00'
    assert race_to_10.parse_as_of(explicit)==dt.datetime.fromisoformat(explicit)
    assert race_to_10.build_parser().parse_args(['--as-of-utc',explicit]).as_of_utc==explicit
    with pytest.raises(ValueError,match='timezone'):
        race_to_10.parse_as_of('2026-11-22T13:29:00')

def test_race_seasons_follow_as_of_date():
    assert race_to_10.season_candidates(dt.datetime(2026,6,30,tzinfo=UTC))==[(2025,2),(2025,3),(2024,3),(2024,2)]
    assert race_to_10.season_candidates(dt.datetime(2026,7,1,tzinfo=UTC))==[(2026,2),(2026,3),(2025,3),(2025,2)]

def test_injury_index_selects_latest_valid_report_with_aware_cutoff():
    url='https://ak-static.cms.nba.com/Injury-Report_2026-11-22_12_00AM.pdf'
    second='https://ak-static.cms.nba.com/Injury-Report_2026-11-22_1_00AM.pdf'
    html=f'<a href="{url}">first</a><a href="{second}">second</a>'
    rows=injury_archive.index_html(html)
    tip='2026-11-22T08:00:00+00:00'
    selected=injury_archive.select(rows,tip)
    assert selected is not None and selected['url']==second
    assert selected['report_time_utc']=='2026-11-22T06:00:00+00:00'
    assert injury_archive.select(rows,'2026-11-24T12:00:00Z') is None
    assert injury_archive.select([],'2026-11-22T08:00:00Z') is None
    exact=[dict(url='x',report_time_utc='2026-11-20T20:00:00+00:00')]
    assert injury_archive.select(exact,'2026-11-22T08:00:00Z')==exact[0]
    with pytest.raises(ValueError,match='Timezone'):
        injury_archive.select(rows,'2026-11-22T08:00:00')

def test_injury_index_rejects_bad_host_and_filename():
    html='''<a href="https://evil.example/Injury-Report_2026-11-22_1_00AM.pdf">host</a>
    <a href="https://ak-static.cms.nba.com/not-a-report.pdf">filename</a>
    <a href="http://ak-static.cms.nba.com/Injury-Report_2026-11-22_1_00AM.pdf">scheme</a>
    <a href="https://ak-static.cms.nba.com/Injury-Report_2026-11-22_1_00AM.pdf">valid</a>'''
    assert len(injury_archive.index_html(html))==1
    relative=injury_archive.index_html('<a href="/Injury-Report_2026-11-22_1_00AM.pdf">report</a>',
                                       'https://ak-static.cms.nba.com/archive/')
    assert relative[0]['url']=='https://ak-static.cms.nba.com/Injury-Report_2026-11-22_1_00AM.pdf'

def test_injury_index_season_urls_follow_current_date():
    urls=injury_archive.candidate_index_urls(dt.datetime(2026,12,10,tzinfo=UTC))
    assert urls[:2]==['https://official.nba.com/nba-injury-report-2026-27-season/','https://official.nba.com/nba-injury-report-2025-26-season/']
    assert injury_archive.candidate_index_urls(dt.datetime(2026,6,30,tzinfo=UTC))[0].endswith('2025-26-season/')

def test_ledger_serializes_threaded_appends_and_rejects_duplicates(tmp_path):
    path=tmp_path/'ledger.csv';now=dt.datetime(2026,12,10,12,tzinfo=UTC)
    with ThreadPoolExecutor(max_workers=8) as pool:
        list(pool.map(lambda i:append(path,_forecast(str(i),now),now),range(24)))
    rows=read_rows(path)
    assert len(rows)==24
    assert list(rows[0])==LEDGER_FIELDS
    with pytest.raises(ValueError,match='Duplicate'):
        append(path,_forecast('0',now),now)

def test_ledger_serializes_process_appends(tmp_path):
    path=str(tmp_path/'process-ledger.csv');now=dt.datetime(2026,12,10,12,tzinfo=UTC)
    ctx=multiprocessing.get_context('spawn')
    processes=[ctx.Process(target=_process_append,args=((path,str(i),now),)) for i in range(8)]
    for process in processes:process.start()
    for process in processes:process.join(30)
    assert all(process.exitcode==0 for process in processes)
    assert len(read_rows(path))==8

def test_ledger_rejects_header_corruption_without_appending(tmp_path):
    path=tmp_path/'bad.csv';path.write_text('forecast_id,tipoff_at_utc\nold,2026-12-10T14:00:00Z\n',encoding='utf-8')
    now=dt.datetime(2026,12,10,12,tzinfo=UTC)
    with pytest.raises(ValueError,match='header'):
        append(path,_forecast('new',now),now)
    assert path.read_text(encoding='utf-8').endswith('old,2026-12-10T14:00:00Z\n')

def test_ledger_appends_after_existing_final_row_without_newline(tmp_path):
    path=tmp_path/'ledger.csv';now=dt.datetime(2026,12,10,12,tzinfo=UTC)
    append(path,_forecast('first',now),now)
    path.write_bytes(path.read_bytes().rstrip(b'\r\n'))
    append(path,_forecast('second',now),now)
    assert [row['forecast_id'] for row in read_rows(path)]==['first','second']

def test_player_ledger_appends_without_rewriting_prior_rows(tmp_path):
    path=tmp_path/'players.csv';now=dt.datetime(2026,12,10,12,tzinfo=UTC)
    append_many(path,[_forecast('first',now,PLAYER_FIELDS)],now,PLAYER_FIELDS)
    append_many(path,[_forecast('second',now,PLAYER_FIELDS)],now,PLAYER_FIELDS)
    assert [row['forecast_id'] for row in read_rows(path,PLAYER_FIELDS)]==['first','second']
    with pytest.raises(ValueError,match='Duplicate'):
        append_many(path,[_forecast('first',now,PLAYER_FIELDS)],now,PLAYER_FIELDS)

def test_player_settlement_distinguishes_appearance_pending_and_unsettled():
    forecasts=[]
    for fid,gid,pid,team,opponent in [('obs','1','10','BOS','NYK'),('dnp','1','11','BOS','NYK'),
                                      ('pending','2','20','LAL','GSW'),('unsettled','3','30','DAL','HOU')]:
        forecasts.append(dict(forecast_id=fid,game_id='espn:'+gid,player_id=pid,team=team,opponent=opponent,
                              created_at_utc='2026-12-09T12:00:00Z',tipoff_at_utc='2026-12-09T18:00:00Z',
                              **{f'{k}_{metric}':value for k in ['Pts','REB','AST','3PM','PRA']
                                 for metric,value in [('mean',10.),('p10',5.),('p90',15.)]}))
    actual=pd.DataFrame([
        {'game_id':'1','Player ID':10,'Team':'BOS','Opp':'NYK','Pts':10,'REB':2,'AST':3,'3PM':1},
        {'game_id':'1','Player ID':12,'Team':'NYK','Opp':'BOS','Pts':8,'REB':3,'AST':2,'3PM':0},
        {'game_id':'3','Player ID':31,'Team':'DAL','Opp':'HOU','Pts':8,'REB':3,'AST':2,'3PM':0},
    ])
    result=evaluate(pd.DataFrame(forecasts),actual,{'espn:1','espn:3'})
    assert result['observed_appearances']==1
    assert result['not_observed_confirmed']==1
    assert result['pending_game']==1
    assert result['unavailable_or_unsettled']==1

def test_only_two_sided_final_team_results_are_confirmed():
    teams=pd.DataFrame([
        {'game_id':'1','Team':'BOS','Opp':'NYK','Pts':110},
        {'game_id':'1','Team':'NYK','Opp':'BOS','Pts':100},
        {'game_id':'2','Team':'LAL','Opp':'GSW','Pts':100},
        {'game_id':'3','Team':'DAL','Opp':'HOU','Pts':0},
        {'game_id':'3','Team':'HOU','Opp':'DAL','Pts':90},
    ])
    assert confirmed_team_games(teams)=={'espn:1'}

def test_live_schedule_and_freshness_guards(monkeypatch):
    from axiom import live
    now=dt.datetime(2026,12,10,12,tzinfo=UTC)
    tip=now+dt.timedelta(hours=3)
    event={'id':'123','date':tip.isoformat(),'season':{'type':2},
           'competitions':[{'status':{'type':{'state':'pre','name':'STATUS_SCHEDULED'}},'competitors':[
               {'homeAway':'home','team':{'abbreviation':'BOS'}},
               {'homeAway':'away','team':{'abbreviation':'NYK'}}]}]}
    class Response:
        def __init__(self,events):self.events=events
        def json(self):return {'events':self.events}
    calls=[0]
    def fake_get(*args,**kwargs):
        calls[0]+=1
        return Response([event] if calls[0]==1 else [])
    monkeypatch.setattr(live,'get',fake_get)
    games=schedule(now)
    assert len(games)==1 and games[0]['game_id']=='espn:123'
    today=pd.Timestamp('2026-12-10')
    assert require_fresh(pd.Timestamp('2026-12-07'),today)==pd.Timestamp('2026-12-07')
    with pytest.raises(ValueError,match='stale or missing'):
        require_fresh(pd.Timestamp('2026-12-06'),today)
    with pytest.raises(ValueError,match='stale or missing'):
        require_fresh(pd.NaT,today)
