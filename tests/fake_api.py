"""httpx MockTransport that imitates the Husqvarna Automower Connect API."""
import json, httpx, copy
MOWER_ID='d08a9b00-0000-0000-0000-000000000001'
STATE={'activity':'CHARGING','state':'RESTRICTED','battery':55,'errorCode':0,'blade':3551760,'restricted':'PARK_OVERRIDE'}
CALLS=[]
def mower_payload():
    return {'data':{'type':'mower','id':MOWER_ID,'attributes':{
        'system':{'name':'Brabander R4','model':'HUSQVARNA AUTOMOWER® 430X NERA'},
        'battery':{'batteryPercent':STATE['battery']},
        'mower':{'mode':'MAIN_AREA','activity':STATE['activity'],'state':STATE['state'],'errorCode':STATE['errorCode']},
        'planner':{'nextStartTimestamp':0,'override':{'action':'NOT_ACTIVE'},'restrictedReason':STATE['restricted']},
        'positions':[{'latitude':50.8401,'longitude':4.3401}],
        'settings':{'cuttingHeight':5,'headlight':{'mode':'EVENING_ONLY'}},
        'statistics':{'numberOfChargingCycles':1234,'totalCuttingTime':3551760,'cuttingBladeUsageTime':STATE['blade']},
        'metadata':{'connected':True,'statusTimestamp':0}}}}
def handler(request: httpx.Request):
    url=str(request.url); CALLS.append((request.method,url,request.headers.get('content-type'),request.content))
    if 'oauth2/token' in url:
        return httpx.Response(200,json={'access_token':'tok123','expires_in':86399,'token_type':'Bearer','provider':'husqvarna'})
    if request.method=='GET' and url.endswith('/mowers'):
        p=mower_payload()['data']; return httpx.Response(200,json={'data':[p]})
    if request.method=='GET' and url.endswith(MOWER_ID):
        return httpx.Response(200,json=mower_payload())
    if request.method=='POST' and url.endswith('/resetCuttingBladeUsageTime'):
        if request.headers.get('content-type') not in ('application/vnd.api+json','application/json'):
            return httpx.Response(400,json={'errors':[{'title':'Illegal argument','detail':'Unsupported Media Type'}]})
        STATE['blade']=0; return httpx.Response(202)
    if request.method=='POST' and url.endswith('/actions'):
        body=json.loads(request.content); t=body['data']['type']
        if t=='ParkUntilFurtherNotice': STATE.update(activity='PARKED_IN_CS',state='RESTRICTED')
        if t in ('Start','ResumeSchedule'): STATE.update(activity='MOWING',state='IN_OPERATION',restricted='NONE')
        return httpx.Response(202,json={'data':{'type':t}})
    if request.method=='POST' and url.endswith('/settings'):
        return httpx.Response(202,json={})
    return httpx.Response(404,json={'message':'not found'})
_real=httpx.Client
def install():
    httpx.Client=lambda *a,**kw: _real(*a, transport=httpx.MockTransport(handler), **kw)
