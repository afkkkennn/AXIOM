"""Optional documented odds feed; capture only contemporaneous paired quotes.
API key remains in environment; never serialize request URLs with credentials.
"""
import datetime as dt
import json,math,os,re,unicodedata
from pathlib import Path
import requests
import pandas as pd
from axiom.live import UTC,schedule
from axiom.alpha8_players import append_rows

OUT=Path('tracking/alpha8')
BASE='https://api.the-odds-api.com/v4/sports/basketball_nba'
TEAMS=dict(zip(
['Atlanta Hawks','Boston Celtics','Brooklyn Nets','Charlotte Hornets','Chicago Bulls','Cleveland Cavaliers','Dallas Mavericks','Denver Nuggets','Detroit Pistons','Golden State Warriors','Houston Rockets','Indiana Pacers','Los Angeles Clippers','Los Angeles Lakers','Memphis Grizzlies','Miami Heat','Milwaukee Bucks','Minnesota Timberwolves','New Orleans Pelicans','New York Knicks','Oklahoma City Thunder','Orlando Magic','Philadelphia 76ers','Phoenix Suns','Portland Trail Blazers','Sacramento Kings','San Antonio Spurs','Toronto Raptors','Utah Jazz','Washington Wizards'],
'ATL BOS BKN CHA CHI CLE DAL DEN DET GSW HOU IND LAC LAL MEM MIA MIL MIN NOP NYK OKC ORL PHI PHX POR SAC SAS TOR UTA WAS'.split()))
TEAMS['LA Clippers']='LAC'
PROP={'player_points':'Pts','player_rebounds':'REB','player_assists':'AST','player_threes':'3PM','player_points_rebounds_assists':'PRA'}

def name_key(s):
    return ''.join(c for c in unicodedata.normalize('NFKD',str(s)).casefold() if c.isalnum() and not unicodedata.combining(c))

def utc(s):
    if not isinstance(s,str) or not re.search(r'(Z|[+-]\d\d:\d\d)$',s):raise ValueError('Timezone required')
    return pd.Timestamp(s).tz_convert('UTC')

def match_event(event,games):
    try:tip=utc(event['commence_time'])
    except (KeyError,ValueError):return None
    h,a=TEAMS.get(event.get('home_team')),TEAMS.get(event.get('away_team'))
    hits=[g for g in games if g['home']==h and g['away']==a and abs((tip-pd.Timestamp(g['tipoff'])).total_seconds())<=1800]
    return hits[0] if len(hits)==1 else None

def parse(event,g,retrieved,url):
    retrieved=pd.Timestamp(retrieved);tip=pd.Timestamp(g['tipoff'])
    if retrieved>=tip:return []
    if match_event(event,[g]) is None:return []
    rows=[]
    for book in event.get('bookmakers',[]):
        if not book.get('key'):continue
        for market in book.get('markets',[]):
            k=market.get('key')
            if k not in ['h2h','spreads','totals',*PROP]:continue
            try:updated=utc(market.get('last_update') or book.get('last_update'))
            except (ValueError,TypeError):continue
            if updated>retrieved or retrieved-updated>pd.Timedelta(hours=6):continue
            pairs={}
            for o in market.get('outcomes',[]):
                try:
                    price=float(o['price'])
                    if not math.isfinite(price) or price<=1:continue
                    if k in ('h2h','spreads'):
                        side='a' if o['name']==event['home_team'] else 'b' if o['name']==event['away_team'] else None
                        line=0. if k=='h2h' else float(o['point'])*(1 if side=='a' else -1)
                        player=''
                    else:
                        side={'Over':'a','Under':'b'}.get(o['name'])
                        line=float(o['point'])
                        player=name_key(o.get('description','')) if k in PROP else ''
                        if k in PROP and not player:continue
                    if side is None or not math.isfinite(line):continue
                    ident=(player,line)
                    p=pairs.setdefault(ident,{'a':[],'b':[]});p[side].append(price)
                except (ValueError,KeyError,TypeError):continue
            for (player,line),p in pairs.items():
                if len(p['a'])!=1 or len(p['b'])!=1:continue
                rows.append(dict(game_id=g['game_id'],book=book['key'],market=k,stat=PROP.get(k,''),
                    player_key=player,line=line,price_a=p['a'][0],price_b=p['b'][0],
                    observed_at_utc=retrieved.isoformat(),provider_updated_at_utc=updated.isoformat(),
                    tipoff_at_utc=tip.isoformat(),source_url=url,provider_event_id=str(event['id'])))
    return rows

def run():
    OUT.mkdir(parents=True,exist_ok=True)
    key=os.getenv('ODDS_API_KEY','').strip()
    report={'status':'missing_api_key','captured_rows':0,'source':BASE}
    rows=[];errors=[];unmatched=0
    if key:
        def query(url,markets):
            try:
                r=requests.get(url,params={'apiKey':key,'regions':'us','markets':markets,'oddsFormat':'decimal'},timeout=(10,30))
                if r.status_code!=200:raise RuntimeError('HTTP '+str(r.status_code))
                return r.json(),dt.datetime.now(UTC),r.headers.get('x-requests-remaining')
            except requests.RequestException as e:raise RuntimeError(type(e).__name__) from None
        try:
            now=dt.datetime.now(UTC);games=schedule(now)
            url=BASE+'/odds'
            events,ts,quota=query(url,'h2h,spreads,totals')
            matched=[]
            for e in events:
                g=match_event(e,games)
                if g is None:unmatched+=1;continue
                matched.append((e,g));rows+=parse(e,g,ts,url)
            # Limit optional prop requests to protect quota. Earliest games first.
            limit=max(0,min(15,int(os.getenv('ODDS_PROP_EVENT_LIMIT','4'))))
            for e,g in sorted(matched,key=lambda x:x[1]['tipoff'])[:limit]:
                eid=str(e['id'])
                if not re.fullmatch(r'[A-Za-z0-9_-]+',eid):continue
                url=BASE+'/events/'+eid+'/odds'
                try:
                    event,ts,quota=query(url,','.join(PROP))
                    rows+=parse(event,g,ts,url)
                except (RuntimeError,ValueError,KeyError,TypeError) as ex:errors.append(type(ex).__name__+': event odds unavailable')
            report={'status':'captured' if rows else 'no_eligible_quotes','captured_rows':len(rows),'unmatched_events':unmatched,'remaining_quota':quota,'errors':errors,'source':BASE}
        except (RuntimeError,requests.RequestException,ValueError,TypeError,KeyError) as ex:
            report={'status':'provider_or_schedule_failure','captured_rows':len(rows),'error_type':type(ex).__name__,'source':BASE}
    if rows:
        append_rows(OUT/'market_snapshots.csv',rows,['game_id','book','market','player_key','line','observed_at_utc'])
    (OUT/'odds_collection.json').write_text(json.dumps(report,indent=2)+'\n')
    print(json.dumps(report))
if __name__=='__main__':run()
