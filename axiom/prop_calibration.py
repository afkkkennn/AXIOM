"""Conditional player-stat threshold probabilities with chronological calibration."""
import numpy as np
import pandas as pd
from sklearn.isotonic import IsotonicRegression
from sklearn.metrics import brier_score_loss,log_loss
STATS=('Pts','REB','AST','3PM','PRA')
# Fixed integer event thresholds, defined before validation. A threshold of 10 means >=10.
THRESHOLDS={'Pts':[5,10,15,20,25,30],'REB':[2,4,6,8,10,12],
            'AST':[2,4,6,8,10],'3PM':[1,2,3,4],'PRA':[10,15,20,25,30,35,40]}
def residual_prob(mean,threshold,residuals):
    r=np.asarray(residuals,float)
    if not len(r) or not np.isfinite(r).all():raise ValueError('Invalid residuals')
    # Stat draws are nonnegative integers; half point rounding boundary.
    return float((np.count_nonzero(r+mean>=threshold-.5)+1)/(len(r)+2))

def fit_calibration(reference,calibration):
    """Both inputs must be independently issued chronological forecasts.
    Uses pooled residuals from reference only, then disjoint calibration events."""
    a=reference.copy();b=calibration.copy()
    da=pd.to_datetime(a.date);db=pd.to_datetime(b.date)
    if a.empty or b.empty or da.max()>=db.min():raise ValueError('Chronological separation required')
    result={}
    for stat in STATS:
        residual=(a[stat+'_actual']-a[stat+'_opponent']).to_numpy(float)
        x=[];y=[]
        for t in THRESHOLDS[stat]:
            means=b[stat+'_opponent'].to_numpy(float)
            # Search sorted residuals rather than materializing all pairs.
            sorted_r=np.sort(residual)
            p=(len(sorted_r)-np.searchsorted(sorted_r,t-.5-means)+1)/(len(sorted_r)+2)
            x.extend(p);y.extend(b[stat+'_actual'].ge(t).astype(int))
        if len(x)<200 or len(set(y))<2:raise ValueError('Insufficient calibration events')
        iso=IsotonicRegression(out_of_bounds='clip',y_min=.005,y_max=.995).fit(x,y)
        result[stat]=(residual,iso)
    return result

def probabilities(models,stat,mean):
    residual,iso=models[stat]
    return {t:float(iso.predict([residual_prob(mean,t,residual)])[0]) for t in THRESHOLDS[stat]}

def evaluate(rows):
    """Only settle observed appearances; non-appearances require verified DNP policy."""
    if rows.empty:return {'n':0,'status':'no observed outcomes'}
    if rows.duplicated(['game_id','player_id','stat','threshold']).any():raise ValueError('Duplicate prop event')
    p=rows.probability.to_numpy(float);y=rows.actual.ge(rows.threshold).astype(int)
    if not np.isfinite(p).all() or not ((p>0)&(p<1)).all():raise ValueError('Invalid probability')
    bins=[]
    for lo in np.arange(0,1,.1):
        mask=(p>=lo)&(p<lo+.1)
        if mask.any():bins.append({'n':int(mask.sum()),'forecast':float(p[mask].mean()),'observed':float(y[mask].mean())})
    return {'n':len(rows),'unique_games':int(rows.game_id.nunique()),'brier':float(brier_score_loss(y,p)),
            'log_loss':float(log_loss(y,p,labels=[0,1])),'accuracy':float(((p>=.5)==y).mean()),
            'calibration_bins':bins,'warning':'Correlated thresholds; not independent observations or betting hit rate'}
