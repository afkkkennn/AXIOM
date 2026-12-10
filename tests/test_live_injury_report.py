import datetime as dt
import pandas as pd
import pytest
from axiom.live_injury_report import parse_cells,resolve,candidates,report_time,player_key
def test_carry_cells_and_submission():
    cells=[
      ['12/01/2026','07:00 (ET)','IND@CLE','Indiana Pacers','Haliburton, Tyrese','Probable','Hamstring'],
      ['','','','','McConnell, T.J.','Questionable','Hamstring'],
      ['','','','Cleveland Cavaliers','Mobley, Evan','Out','Toe'],
      ['','','MEM@PHI','Memphis Grizzlies','NOT YET SUBMITTED','',''],
      ['','','','Philadelphia 76ers','NO INJURIES TO REPORT','','']]
    rows=parse_cells(cells)
    assert rows[1]['team']=='IND'
    assert rows[3]['status']=='not_submitted'
    assert rows[4]['status']=='no_injuries_reported'
    game={'game_id':'x','date':pd.Timestamp('2026-12-01'),'home':'CLE','away':'IND','tipoff':pd.Timestamp('2026-12-02T00:00:00Z')}
    meta={'report_at_utc':'2026-12-01T15:00:00Z'}
    rec,cov=resolve(rows,[game],{'IND':{'10':'Tyrese Haliburton','11':'T.J. McConnell'},'CLE':{'12':'Evan Mobley'}},meta)
    assert {r['player_id'] for r in rec}=={'10','11','12'}
    assert all(r['submission']=='submitted' for r in cov)
    assert player_key('Udeh Jr., Ernest')==player_key('Ernest Udeh Jr.')
def test_compact_pdf_tokens():
    cells=[
      ['12/10/2026','07:00(ET)','CHI@ORL','ChicagoBulls','Giddey,Josh','Probable','Hamstring'],
      ['','','','OrlandoMagic','NOINJURIESTOREPORT','',''],
      ['12/11/2026','08:00(ET)','SAS@BOS','SanAntonioSpurs','NOTYETSUBMITTED','','']]
    rows=parse_cells(cells)
    assert rows[0]['team']=='CHI'
    assert rows[1]['team']=='ORL' and rows[1]['status']=='no_injuries_reported'
    assert rows[2]['team']=='SAS' and rows[2]['status']=='not_submitted'
def test_reject_unresolved_team():
    with pytest.raises(ValueError):
        parse_cells([['12/01/2026','07:00 (ET)','IND@CLE','','A, B','Out','']])
def test_report_time_and_cutoff():
    a='https://ak-static.cms.nba.com/referee/injury/Injury-Report_2026-12-01_10_15AM.pdf'
    b=a.replace('10_15AM','11_00AM')
    now=dt.datetime(2026,12,1,15,30,tzinfo=dt.timezone.utc)
    assert report_time(a)==dt.datetime(2026,12,1,15,15,tzinfo=dt.timezone.utc)
    assert candidates(a+' '+b,now)==[a]
