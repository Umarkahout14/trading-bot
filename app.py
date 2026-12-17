"""Local Binance USD-M Futures testnet bot with Groq-assisted classic 5m signals."""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlencode
from datetime import datetime
import hashlib, hmac, json, math, threading, time, urllib.request, urllib.error, webbrowser, re, base64, os, ssl, http.client, sys, signal
IS_WINDOWS=os.name=='nt'
if IS_WINDOWS: import ctypes, ctypes.wintypes

ROOT=Path(__file__).parent
DEFAULT={"BINANCE_API_KEY":"","BINANCE_SECRET_KEY":"","GROQ_API_KEY":"","GROQ_MODEL":"openai/gpt-oss-120b","USE_TESTNET":"true","TIMEFRAME":"5m","LEVERAGE":"3","TRADE_AMOUNT_USDT":"4","MAX_POSITIONS":"3","MAX_PRICE":"0","MIN_VOLUME_24H":"20000000","STOP_LOSS_PCT":"1.2","TAKE_PROFIT_PCT":"3","TRAIL_DISTANCE_PCT":"0.8","PARTIAL_TP_PCT":"0.6","PARTIAL_CLOSE_PCT":"50","CHECK_INTERVAL":"10","AI_CONFIDENCE_MIN":"75","INITIAL_BALANCE_USDT":"33","TARGET_BALANCE_USDT":"100","RISK_PER_TRADE_PCT":"0.5","MAX_DAILY_LOSS_PCT":"2","MAX_SPREAD_PCT":"0.15","MIN_ATR_PCT":"0.12","MAX_ATR_PCT":"1.8","MIN_VOLUME_RATIO":"1.0","STOP_ATR_X":"1.5","TAKE_PROFIT_R":"2.2","TRAIL_ATR_X":"0.8","PARTIAL_AT_R":"1.0"}
cfg=DEFAULT.copy(); logs=[]; positions={}; history=[]; realized_net=0.0; running=False; worker=None; stop_event=threading.Event(); lock=threading.RLock(); start_time=0
market_cache={}
env_file_vars={}
BASE_TEST="https://demo-fapi.binance.com"; BASE_LIVE="https://fapi.binance.com"

ENV_PATH=ROOT/'.env'
def load_env_config():
    if ENV_PATH.exists():
        try:
            for raw in ENV_PATH.read_text(encoding='utf-8-sig',errors='ignore').splitlines():
                line=raw.strip()
                if not line or line.startswith('#') or '=' not in line: continue
                if line.startswith('export '): line=line[7:].strip()
                k,v=line.split('=',1); k=k.strip(); v=v.strip()
                if len(v)>=2 and v[0]==v[-1] and v[0] in ('"',"'"): v=v[1:-1]
                env_file_vars[k]=v
                if k in DEFAULT and v!='': cfg[k]=v
        except OSError: pass
    for k in DEFAULT:
        v=os.environ.get(k)
        if v is not None and v.strip()!='': cfg[k]=v.strip()

def env_get(name,default=''):
    v=os.environ.get(name)
    if v is not None and v.strip()!='': return v.strip()
    return env_file_vars.get(name,default)

def env_bool(name,default=False):
    val=env_get(name,'')
    if not val: return default
    return val.lower() in ('1','true','yes','on')

load_env_config()

def load_groq_key():
    path=Path.home()/"Desktop"/"GroqApi.txt"
    try:
        match=re.search(r'gsk_[A-Za-z0-9_-]+',path.read_text(encoding='utf-8',errors='ignore'))
        return match.group(0) if match else ""
    except OSError: return ""
cfg['GROQ_API_KEY']=load_groq_key() or cfg.get('GROQ_API_KEY','')
SECURE_PATH=ROOT/'credentials.dpapi'
SECRETS_JSON_PATH=ROOT/'.secrets.json'
POSITIONS_PATH=ROOT/'positions_recovery.json'
HISTORY_PATH=ROOT/'trade_history.json'

if IS_WINDOWS:
    class DATA_BLOB(ctypes.Structure):
        _fields_=[('cbData',ctypes.wintypes.DWORD),('pbData',ctypes.POINTER(ctypes.c_byte))]
    def dpapi(data,protect):
        raw=data.encode('utf-8') if isinstance(data,str) else bytes(data)
        buf=ctypes.create_string_buffer(raw); inp=DATA_BLOB(len(raw),ctypes.cast(buf,ctypes.POINTER(ctypes.c_byte))); out=DATA_BLOB()
        fn=ctypes.windll.crypt32.CryptProtectData if protect else ctypes.windll.crypt32.CryptUnprotectData
        if not fn(ctypes.byref(inp),None,None,None,None,1,ctypes.byref(out)): raise OSError('Windows credential encryption failed')
        try: result=ctypes.string_at(out.pbData,out.cbData)
        finally: ctypes.windll.kernel32.LocalFree(out.pbData)
        return result
def load_saved_secrets():
    if IS_WINDOWS:
        if not SECURE_PATH.exists(): return
        try:
            encrypted=base64.b64decode(SECURE_PATH.read_text(encoding='ascii').strip(),validate=True)
            secret=json.loads(dpapi(encrypted,False).decode('utf-8'))
            for k,v in secret.items():
                if k in ('BINANCE_API_KEY','BINANCE_SECRET_KEY','GROQ_API_KEY') and v: cfg[k]=str(v).strip()
        except Exception as e:
            message='Saved encrypted API keys could not be read; re-enter Binance keys in the dashboard and Save.'
            logs.append(datetime.now().strftime('%H:%M:%S')+' | '+message)
            print(message,flush=True)
        return
    if not SECRETS_JSON_PATH.exists(): return
    try:
        secret=json.loads(SECRETS_JSON_PATH.read_text(encoding='utf-8'))
        if isinstance(secret,dict):
            for k,v in secret.items():
                if k in ('BINANCE_API_KEY','BINANCE_SECRET_KEY','GROQ_API_KEY') and v: cfg[k]=str(v).strip()
    except Exception as e:
        message='Saved API keys file could not be read; check .env or re-save keys in dashboard.'
        logs.append(datetime.now().strftime('%H:%M:%S')+' | '+message)
        print(message,flush=True)
def save_secrets():
    payload={k:cfg[k] for k in ('BINANCE_API_KEY','BINANCE_SECRET_KEY','GROQ_API_KEY')}
    if IS_WINDOWS:
        encrypted=dpapi(json.dumps(payload),True); SECURE_PATH.write_text(base64.b64encode(encrypted).decode('ascii'))
        return
    SECRETS_JSON_PATH.write_text(json.dumps(payload,indent=2),encoding='utf-8')
    try: os.chmod(SECRETS_JSON_PATH,0o600)
    except OSError: pass
load_saved_secrets()
try:
    saved_history=json.loads(HISTORY_PATH.read_text(encoding='utf-8-sig'))
    if isinstance(saved_history,list):
        history.extend(x for x in saved_history if isinstance(x,dict))
        realized_net=sum(float(x.get('net_usdt',0)) for x in history)
except (OSError,ValueError,TypeError):
    pass
try:
    saved_positions=json.loads(POSITIONS_PATH.read_text(encoding='utf-8-sig'))
    if isinstance(saved_positions,list): positions.update({p['symbol']:p for p in saved_positions if isinstance(p,dict) and p.get('symbol')})
except (OSError,ValueError,KeyError): pass

def log(s):
    with lock: logs.append(datetime.now().strftime('%H:%M:%S')+' | '+str(s)); del logs[:-400]
    print(s,flush=True)

def save_history():
    try: HISTORY_PATH.write_text(json.dumps(history[-1000:],indent=2),encoding='utf-8')
    except OSError as e: log(f'Trade history save failed: {e}')

def request(url,method="GET",headers=None,data=None,timeout=15):
    req=urllib.request.Request(url,data=data,headers=headers or {},method=method)
    attempts=3 if method=='GET' else 1
    for attempt in range(attempts):
        try:
            with urllib.request.urlopen(req,timeout=timeout) as r: return json.loads(r.read().decode())
        except urllib.error.HTTPError as e:
            body=e.read().decode(errors='replace')
            if method=='GET' and e.code in (408,429,500,502,503,504) and attempt+1<attempts:
                try: delay=min(8,max(1,float(e.headers.get('Retry-After',0))))
                except (TypeError,ValueError): delay=2**attempt
                time.sleep(delay); continue
            raise RuntimeError(f"HTTP {e.code}: {body[:500]}")
        except (urllib.error.URLError,TimeoutError,ssl.SSLError,http.client.RemoteDisconnected) as e:
            if method!='GET' or attempt+1>=attempts:
                raise RuntimeError(f"{method} network request failed after {attempt+1} attempt(s): {e}") from e
            time.sleep(1.5*(attempt+1))

class Binance:
    def __init__(self): self.base=BASE_TEST if cfg['USE_TESTNET'].lower()=='true' else BASE_LIVE; self.key=cfg['BINANCE_API_KEY']; self.secret=cfg['BINANCE_SECRET_KEY'].encode(); self.offset=0
    def call(self,path,params=None,signed=False,method='GET'):
        p=dict(params or {}); headers={'X-MBX-APIKEY':self.key,'User-Agent':'classic-5m-desktop/1'}
        if signed:
            p['timestamp']=int(time.time()*1000)+self.offset; p['recvWindow']=10000
            query=urlencode(p); p['signature']=hmac.new(self.secret,query.encode(),hashlib.sha256).hexdigest()
        query=urlencode(p); url=self.base+path+(('?'+query) if method=='GET' and query else '')
        body=query.encode() if method!='GET' and query else None
        if body: headers['Content-Type']='application/x-www-form-urlencoded'
        try: return request(url,method,headers,body)
        except RuntimeError as e:
            if signed and '-1021' in str(e):
                srv=request(self.base+'/fapi/v1/time'); self.offset=int(srv['serverTime'])-int(time.time()*1000); return self.call(path,params,False if False else True,method)
            raise
    def public(self,path,p=None): return request(self.base+path+(('?'+urlencode(p)) if p else ''))
    def signed(self,path,p=None,method='GET'): return self.call(path,p,True,method)

def ema(vals,n):
    k=2/(n+1); out=[vals[0]]
    for x in vals[1:]: out.append(x*k+out[-1]*(1-k))
    return out
def indicators(rows):
    candles=rows[:-1]
    if len(candles)<60: raise ValueError('Need at least 60 completed candles.')
    closes=[float(x[4]) for x in candles]; highs=[float(x[2]) for x in candles]; lows=[float(x[3]) for x in candles]; vols=[float(x[5]) for x in candles]
    e20,e50=ema(closes,20),ema(closes,50); dif=[a-b for a,b in zip(ema(closes,12),ema(closes,26))]; sig=ema(dif,9)
    gains=[]; losses=[]
    for a,b in zip(closes[-15:],closes[-14:]): gains.append(max(b-a,0)); losses.append(max(a-b,0))
    ag=sum(gains)/14; al=sum(losses)/14; rsi=100 if al==0 else 100-100/(1+ag/al)
    trs=[max(highs[i]-lows[i],abs(highs[i]-closes[i-1]),abs(lows[i]-closes[i-1])) for i in range(1,len(candles))]
    atr=sum(trs[-14:])/14
    return {"price":closes[-1],"ema20":e20[-1],"ema50":e50[-1],"ema20_prev":e20[-2],"ema50_prev3":e50[-4],"macd":dif[-1],"signal":sig[-1],"rsi":rsi,"volratio":vols[-1]/(sum(vols[-21:-1])/20 or 1),"prev":closes[-2],"prev_high":highs[-2],"prev_low":lows[-2],"atr":atr,"atr_pct":atr/closes[-1]*100}

def cached_indicators(b,symbol,interval):
    now=time.monotonic(); ttl={'5m':30,'15m':60,'1h':180}[interval]; key=(symbol,interval)
    cached=market_cache.get(key)
    if cached and now-cached[0]<ttl: return cached[1]
    result=indicators(b.public('/fapi/v1/klines',{'symbol':symbol,'interval':interval,'limit':100}))
    market_cache[key]=(now,result)
    return result

def pullback_signal(fast,mid,slow):
    def trend(m,side,require_slope=True):
        if side=='LONG': return m['ema20']>m['ema50'] and (not require_slope or m['ema50']>m['ema50_prev3']) and m['price']>m['ema20']
        return m['ema20']<m['ema50'] and (not require_slope or m['ema50']<m['ema50_prev3']) and m['price']<m['ema20']
    atr_pct=fast['atr_pct']
    if not float(cfg['MIN_ATR_PCT'])<=atr_pct<=float(cfg['MAX_ATR_PCT']): return None,'atr'
    if fast['volratio']<float(cfg['MIN_VOLUME_RATIO']): return None,'volume'
    aligned=[side for side in ('LONG','SHORT') if trend(mid,side) and trend(slow,side)]
    if not aligned: return None,'trend_alignment'
    for side in aligned:
        pullback=fast['prev_low']<=fast['ema20_prev']*1.002 if side=='LONG' else fast['prev_high']>=fast['ema20_prev']*0.998
        if side=='LONG': confirmation=fast['price']>fast['prev'] and 45<=fast['rsi']<=75 and (fast['price']>fast['ema20'] or fast['macd']>fast['signal'])
        else: confirmation=fast['price']<fast['prev'] and 25<=fast['rsi']<=55 and (fast['price']<fast['ema20'] or fast['macd']<fast['signal'])
        if confirmation: return side,'pullback' if pullback else 'continuation'
    return None,'confirmation'

def ai_signal(symbol,m):
    requested=[x.strip() for x in cfg.get('GROQ_MODEL',DEFAULT['GROQ_MODEL']).split(',') if x.strip()]
    prompt=(f"You are a conservative second-opinion veto filter, not an entry generator. Return ONLY JSON {{\"bias\":\"BULLISH|BEARISH|NEUTRAL\",\"confidence\":0-100,\"reason\":\"short\"}}. "
            f"The rule-based bot proposes {m.get('candidate','NONE')}; its hard checks already passed: 15m and 1h trend alignment, 5m price/momentum confirmation, relative volume >= {cfg['MIN_VOLUME_RATIO']}, ATR% {cfg['MIN_ATR_PCT']}..{cfg['MAX_ATR_PCT']}, spread <= {cfg['MAX_SPREAD_PCT']}%, and target at {cfg['TAKE_PROFIT_R']}R. "
            f"Use the metrics below to identify only clear evidence against the candidate. If evidence is mixed or insufficient, answer NEUTRAL with low confidence; do not invent data. "
            f"15m: trend={m.get('trend15m')}, EMA20={m.get('ema20_15m')}, EMA50={m.get('ema50_15m')}, RSI={m.get('rsi_15m')}. "
            f"1h: trend={m.get('trend1h')}, EMA20={m.get('ema20_1h')}, EMA50={m.get('ema50_1h')}, RSI={m.get('rsi_1h')}. "
            f"{symbol} 5m: price={m['price']}, EMA20={m['ema20']}, EMA50={m['ema50']}, RSI={m['rsi']:.1f}, MACD={m['macd']}, signal={m['signal']}, volume ratio={m['volratio']:.2f}, ATR%={m['atr_pct']:.3f}, spread%={m.get('spread_pct',99):.3f}.")
    headers={'Authorization':'Bearer '+cfg['GROQ_API_KEY'],'Content-Type':'application/json','User-Agent':'classic-5m-desktop/1'}
    available={x.get('id') for x in request('https://api.groq.com/openai/v1/models',headers=headers).get('data',[])}
    models=[x for x in requested if x in available]
    if not models: models=[x for x in ('openai/gpt-oss-120b','openai/gpt-oss-20b') if x in available]
    if not models: raise RuntimeError('No configured Groq model is available to this key.')
    errors=[]
    for model in models:
        data=json.dumps({"model":model,"messages":[{"role":"user","content":prompt}],"temperature":0.2,"max_completion_tokens":512,"reasoning_effort":"low","reasoning_format":"hidden","response_format":{"type":"json_object"}}).encode()
        try:
            out=request('https://api.groq.com/openai/v1/chat/completions','POST',headers,data,25)
            msg=out['choices'][0]['message']; content=(msg.get('content') or '').replace('```json','').replace('```','').strip()
            if not content: raise RuntimeError('Groq returned an empty message; finish_reason='+str(out['choices'][0].get('finish_reason')))
            a=content.find('{'); z=content.rfind('}')+1
            result=json.loads(content[a:z]); result['model_used']=model; return result
        except Exception as e: errors.append(f'{model}: {str(e)[:160]}')
    raise RuntimeError('All available Groq models failed: '+'; '.join(errors))

def round_step(q,step): return math.floor(q/step)*step if step else q
def signed_float(x): return format(float(x),'.12g')
def account_balance(b):
    rows=b.signed('/fapi/v2/balance'); return float(next((x['balance'] for x in rows if x['asset']=='USDT'),0))
def close_qty(b,symbol,side,qty): return b.signed('/fapi/v1/order',{'symbol':symbol,'side':'SELL' if side=='LONG' else 'BUY','type':'MARKET','quantity':signed_float(qty),'reduceOnly':'true'},'POST')
def protective(b,symbol,side,kind,trigger,qty):
    # Quantity reduce-only conditional orders allow a paired SL and TP; closePosition
    # orders conflict on Binance when two algo orders share the same exit direction.
    return b.signed('/fapi/v1/algoOrder',{'algoType':'CONDITIONAL','symbol':symbol,'side':'SELL' if side=='LONG' else 'BUY','type':kind,'triggerPrice':signed_float(trigger),'quantity':signed_float(qty),'reduceOnly':'true','workingType':'MARK_PRICE'},'POST')

def run_bot():
    global running
    b=Binance(); log('MTF EMA20 reclaim strategy starting | '+('Binance Futures Demo (Testnet)' if b.base==BASE_TEST else 'LIVE'))
    try:
        b.public('/fapi/v1/time'); b.signed('/fapi/v2/balance')
        info=b.public('/fapi/v1/exchangeInfo'); rules={x['symbol']:{f['filterType']:f for f in x['filters']} for x in info['symbols'] if x['symbol'].endswith('USDT') and x['contractType']=='PERPETUAL' and x['status']=='TRADING'}
        log('Binance connection and account check OK.')
        while not stop_event.is_set():
            try:
                ticks=b.public('/fapi/v1/ticker/24hr'); books=b.public('/fapi/v1/ticker/bookTicker'); book_by_sym={x['symbol']:x for x in books}; eligible=[]
                for t in ticks:
                    sym=t['symbol']; r=rules.get(sym)
                    if not r: continue
                    price=float(t['lastPrice']); vol=float(t['quoteVolume'])
                    max_price=float(cfg['MAX_PRICE'])
                    if (max_price<=0 or price<=max_price) and vol>=float(cfg['MIN_VOLUME_24H']): eligible.append((vol,sym,r))
                eligible.sort(reverse=True); log(f"Scan: {len(eligible)} eligible symbols; active {len(positions)}/{cfg['MAX_POSITIONS']}.")
                diag={'checked':0,'no_book':0,'spread':0,'atr':0,'volume':0,'trend_alignment':0,'confirmation':0,'pullback_setups':0,'continuation_setups':0,'groq_errors':0,'ai_rejects':0,'exposure':0,'errors':0,'entries':0}
                today=datetime.now().date().isoformat(); daily_net=sum(float(x.get('net_usdt',0)) for x in history if str(x.get('time','')).startswith(today))+sum(float(p.get('open_pnl_usdt',0)) for p in positions.values())
                daily_limit=float(cfg['INITIAL_BALANCE_USDT'])*float(cfg['MAX_DAILY_LOSS_PCT'])/100
                if daily_net<=-daily_limit: log(f"Daily loss guard active: {daily_net:+.2f} USDT; no new entries today.")
                for _,sym,filters in eligible[:50]:
                    if stop_event.is_set() or len(positions)>=int(cfg['MAX_POSITIONS']) or daily_net<=-daily_limit: break
                    if sym in positions: continue
                    diag['checked']+=1
                    try:
                        book=book_by_sym.get(sym)
                        if not book: diag['no_book']+=1; continue
                        bid=float(book['bidPrice']); ask=float(book['askPrice']); midprice=(bid+ask)/2
                        spread_pct=(ask-bid)/midprice*100 if midprice else 100
                        if spread_pct>float(cfg['MAX_SPREAD_PCT']): diag['spread']+=1; continue
                        fast=cached_indicators(b,sym,'5m')
                        mid=cached_indicators(b,sym,'15m')
                        slow=cached_indicators(b,sym,'1h')
                        candidate,setup_reason=pullback_signal(fast,mid,slow)
                        if not candidate: diag[setup_reason]=diag.get(setup_reason,0)+1; continue
                        diag[setup_reason+'_setups']+=1
                        m=fast.copy(); m.update({'candidate':candidate,'trend15m':mid['ema20']>mid['ema50'] if candidate=='LONG' else mid['ema20']<mid['ema50'],'ema20_15m':mid['ema20'],'ema50_15m':mid['ema50'],'rsi_15m':round(mid['rsi'],1),'trend1h':slow['ema20']>slow['ema50'] if candidate=='LONG' else slow['ema20']<slow['ema50'],'ema20_1h':slow['ema20'],'ema50_1h':slow['ema50'],'rsi_1h':round(slow['rsi'],1),'spread_pct':spread_pct})
                        try: sig=ai_signal(sym,m); bias=sig.get('bias','NEUTRAL').upper(); conf=int(sig.get('confidence',0)); log(f"{sym} Groq veto-check {bias} {conf}%: {sig.get('reason','')}")
                        except Exception as e: diag['groq_errors']+=1; bias='NEUTRAL'; conf=0; log(f"{sym} Groq unavailable ({e}); rule-based setup remains eligible.")
                        expected_bias='BULLISH' if candidate=='LONG' else 'BEARISH'
                        if bias not in (expected_bias,'NEUTRAL') and conf>=int(cfg['AI_CONFIDENCE_MIN']):
                            diag['ai_rejects']+=1; log(f"{sym} skipped: Groq strongly opposes {candidate} ({conf}%)."); continue
                        if bias=='NEUTRAL' or conf<int(cfg['AI_CONFIDENCE_MIN']): log(f"{sym} Groq inconclusive; keeping rule-based setup eligible.")
                        same_side=sum(1 for p in positions.values() if p.get('side')==candidate)
                        if same_side>=2: diag['exposure']+=1; log(f"{sym} skipped: max two same-direction positions reached."); continue
                        b.signed('/fapi/v1/leverage',{'symbol':sym,'leverage':int(cfg['LEVERAGE'])},'POST')
                        step=float(filters['LOT_SIZE']['stepSize']); tick=float(filters['PRICE_FILTER']['tickSize'])
                        risk_distance=fast['atr']*float(cfg['STOP_ATR_X']); risk_budget=float(cfg['INITIAL_BALANCE_USDT'])*float(cfg['RISK_PER_TRADE_PCT'])/100
                        notional_cap=float(cfg['TRADE_AMOUNT_USDT'])*int(cfg['LEVERAGE'])
                        if risk_distance<=0: continue
                        cost_buffer=fast['price']*0.0015
                        qty=round_step(min(risk_budget/(risk_distance+cost_buffer),notional_cap/fast['price']),step)
                        if qty<float(filters['LOT_SIZE']['minQty']) or qty*m['price']<float(filters['MIN_NOTIONAL'].get('notional',5)): continue
                        side='BUY' if candidate=='LONG' else 'SELL'; filled=b.signed('/fapi/v1/order',{'symbol':sym,'side':side,'type':'MARKET','quantity':signed_float(qty)},'POST')
                        entry=float(filled.get('avgPrice') or 0)
                        if entry<=0:
                            executed=float(filled.get('executedQty') or qty); quote=float(filled.get('cumQuote') or 0)
                            entry=quote/executed if quote>0 and executed>0 else float(b.public('/fapi/v1/ticker/price',{'symbol':sym})['price'])
                        risk_distance=fast['atr']*float(cfg['STOP_ATR_X'])
                        sl=entry-risk_distance if candidate=='LONG' else entry+risk_distance
                        tp=entry+risk_distance*float(cfg['TAKE_PROFIT_R']) if candidate=='LONG' else entry-risk_distance*float(cfg['TAKE_PROFIT_R'])
                        sl=round(sl/tick)*tick; tp=round(tp/tick)*tick
                        mark=float(b.public('/fapi/v1/premiumIndex',{'symbol':sym})['markPrice'])
                        if (candidate=='LONG' and not sl<mark<tp) or (candidate=='SHORT' and not tp<mark<sl):
                            log(f"{sym} skipped: SL/TP invalid against live mark price (entry slippage).")
                            close_qty(b,sym,candidate,qty); continue
                        try:
                            so=protective(b,sym,candidate,'STOP_MARKET',sl,qty); to=protective(b,sym,candidate,'TAKE_PROFIT_MARKET',tp,qty)
                        except Exception:
                            log(f"CRITICAL: {sym} protection placement failed; closing entry immediately")
                            close_qty(b,sym,candidate,qty); raise
                        positions[sym]={'symbol':sym,'side':candidate,'entry':entry,'qty':qty,'initial_qty':qty,'step':step,'tick':tick,'sl':sl,'tp':tp,'best':entry,'partial':False,'slid':so.get('algoId'),'tp_algo':to.get('algoId'),'atr':fast['atr'],'risk_pct':risk_distance/entry,'opened':time.time(),'fees':0.0,'funding':0.0}
                        diag['entries']+=1
                        log(f"ENTER {candidate} {sym} @ {entry} | qty {qty} | ATR SL {sl} | 2.2R TP {tp} | risk cap ${risk_budget:.2f}")
                    except Exception as e: diag['errors']+=1; log(f"{sym} scan/order error: {e}")
                log('Filter summary: '+', '.join(f'{k}={v}' for k,v in diag.items()))
                manage(b)
                stop_event.wait(int(cfg['CHECK_INTERVAL']))
            except Exception as e: log('Loop error: '+str(e)); stop_event.wait(5)
    except Exception as e: log('Bot startup failed: '+str(e))
    finally: running=False; log('Bot stopped.')

def manage(b):
    for sym,p in list(positions.items()):
        try:
            live=b.signed('/fapi/v2/positionRisk',{'symbol':sym})
            amt=float(next((x['positionAmt'] for x in live if x['symbol']==sym),0))
            if abs(amt)<p['step']:
                end=int(time.time()*1000); start=int(p['opened']*1000)
                income=b.signed('/fapi/v1/income',{'symbol':sym,'startTime':start,'endTime':end,'limit':1000})
                fees=sum(float(x['income']) for x in income if x.get('incomeType')=='COMMISSION')
                funding=sum(float(x['income']) for x in income if x.get('incomeType')=='FUNDING_FEE')
                log(f"{sym} exchange-closed; commissions {fees:.4f} USDT, funding {funding:+.4f} USDT (realized trade PnL is exchange-reported separately)")
                realized=sum(float(x['income']) for x in income if x.get('incomeType')=='REALIZED_PNL')
                global realized_net
                realized_net+=realized+fees+funding
                record={'time':datetime.now().isoformat(timespec='seconds'),'symbol':sym,'side':p.get('side',''),'entry':p.get('entry',0),'quantity':p.get('initial_qty',p.get('qty',0)),'realized_usdt':realized,'fees_usdt':fees,'funding_usdt':funding,'net_usdt':realized+fees+funding,'reason':'Exchange SL/TP'}
                history.append(record); save_history()
                log(f"{sym} trade result: gross {realized:+.4f} | fees {fees:.4f} | funding {funding:+.4f} | net {realized+fees+funding:+.4f} USDT")
                del positions[sym]; continue
            p['qty']=abs(amt)
            price=float(b.public('/fapi/v1/premiumIndex',{'symbol':sym})['markPrice']); favorable=(price-p['entry'])/p['entry']*100*(1 if p['side']=='LONG' else -1)
            p['mark']=price; p['move_pct']=favorable
            risk_pct=float(p.get('risk_pct',float(cfg['STOP_LOSS_PCT'])/100))*100
            if not p['partial'] and favorable>=risk_pct*float(cfg['PARTIAL_AT_R']):
                q=round_step(p['qty']*float(cfg['PARTIAL_CLOSE_PCT'])/100,p['step'])
                if q<=0 or q>=p['qty']: continue
                close_qty(b,sym,p['side'],q); p['qty']-=q; p['partial']=True; log(f"{sym} partial profit booked {q} ({cfg['PARTIAL_CLOSE_PCT']}%); remaining position trails")
                sign=1 if p['side']=='LONG' else -1
                be=round(p['entry']*(1+sign*0.002)/p['tick'])*p['tick']
                valid=(p['side']=='LONG' and be<price) or (p['side']=='SHORT' and be>price)
                if valid:
                    old_id=p.get('slid'); new_order=protective(b,sym,p['side'],'STOP_MARKET',be,p['qty']); p['sl']=be; p['slid']=new_order.get('algoId')
                    if old_id:
                        try: b.signed('/fapi/v1/algoOrder',{'symbol':sym,'algoId':old_id},'DELETE')
                        except Exception as e: log(f"{sym} previous SL cleanup after partial: {e}")
                    log(f"{sym} remaining position SL moved beyond breakeven {be}")
                old_tp=p.get('tp_algo')
                if old_tp:
                    try: b.signed('/fapi/v1/algoOrder',{'symbol':sym,'algoId':old_tp},'DELETE')
                    except Exception as e: log(f"{sym} old TP cleanup after partial: {e}")
                new_tp=protective(b,sym,p['side'],'TAKE_PROFIT_MARKET',p['tp'],p['qty']); p['tp_algo']=new_tp.get('algoId')
            best=(max if p['side']=='LONG' else min)(p['best'],price); p['best']=best
            p['open_pnl_usdt']=(price-p['entry'])*p['qty']*(1 if p['side']=='LONG' else -1)
            if favorable>=risk_pct*1.25:
                trail_distance=max(float(p.get('atr',p['entry']*0.004))*float(cfg['TRAIL_ATR_X']),p['entry']*0.002)
                new=best-trail_distance if p['side']=='LONG' else best+trail_distance
                new=round(new/p['tick'])*p['tick']
                better=new>p['sl'] if p['side']=='LONG' else new<p['sl']
                if better:
                    if (p['side']=='LONG' and new>=price) or (p['side']=='SHORT' and new<=price):
                        log(f"{sym} trailing update skipped: trigger has crossed current mark."); continue
                    so=protective(b,sym,p['side'],'STOP_MARKET',new,p['qty'])
                    old_id=p['slid']; p['sl']=new; p['slid']=so.get('algoId')
                    if old_id:
                        try: b.signed('/fapi/v1/algoOrder',{'symbol':sym,'algoId':old_id},'DELETE')
                        except Exception as e: log(f"{sym} old SL cleanup: {e}")
                    log(f"{sym} trailing SL updated {new}")
        except Exception as e: log(f"Position manage {sym}: {e}")
    try: POSITIONS_PATH.write_text(json.dumps(list(positions.values()),indent=2),encoding='utf-8')
    except OSError as e: log(f"Position state save failed: {e}")

class Handler(BaseHTTPRequestHandler):
    def log_message(self,*args): pass
    def send(self,code,obj,typ='application/json'):
        data=obj if isinstance(obj,bytes) else json.dumps(obj).encode(); self.send_response(code); self.send_header('Content-Type',typ); self.send_header('Content-Length',str(len(data))); self.end_headers(); self.wfile.write(data)
    def do_GET(self):
        if self.path=='/':
            page=(ROOT/'index.html').read_bytes()
            page=page.replace(b'<label>Max Price<input name="MAX_PRICE" value="1">',b'<label>Max Price (0=any)<input name="MAX_PRICE" value="0">')
            page=page.replace(b'<label>Min Volume<input name="MIN_VOLUME_24H" value="500000">',b'<label>Min Volume USDT<input name="MIN_VOLUME_24H" value="20000000">')
            page=page.replace(b'<label>AI Min %<input name="AI_CONFIDENCE_MIN" value="60"></label>',b'<label>AI Min %<input name="AI_CONFIDENCE_MIN" value="75"></label><label>Risk per trade %<input name="RISK_PER_TRADE_PCT" value="0.5"></label>')
            page=page.replace(b'<label>Risk per trade %<input name="RISK_PER_TRADE_PCT" value="0.5"></label>',b'<label>Risk per trade %<input name="RISK_PER_TRADE_PCT" value="0.5"></label><label>Max Spread %<input name="MAX_SPREAD_PCT" value="0.15"></label><label>Max ATR %<input name="MAX_ATR_PCT" value="1.8"></label><label>Min Volume Ratio<input name="MIN_VOLUME_RATIO" value="1.0"></label>')
            page=page.replace(b'<label>Book Qty %<input name="PARTIAL_CLOSE_PCT" value="70">',b'<label>Book Qty %<input name="PARTIAL_CLOSE_PCT" value="50">')
            page=page.replace(b'<label>Stop Loss %<input name="STOP_LOSS_PCT" value="1.2">',b'<label>Stop ATR x<input name="STOP_ATR_X" value="1.5">')
            page=page.replace(b'<label>Take Profit %<input name="TAKE_PROFIT_PCT" value="3">',b'<label>Target R multiple<input name="TAKE_PROFIT_R" value="2.2">')
            page=page.replace(b'<label>Trail %<input name="TRAIL_DISTANCE_PCT" value="0.8">',b'<label>Trail ATR x<input name="TRAIL_ATR_X" value="0.8">')
            page=page.replace(b'<label>Book Profit %<input name="PARTIAL_TP_PCT" value="0.6">',b'<label>Partial at R<input name="PARTIAL_AT_R" value="1.0">')
            page=page.replace(b'<small>Testnet</small>',b'<small>Futures Demo (Testnet)</small>')
            page=page.replace(b'<button onclick="testGroq()">Test Groq</button>',b'<button onclick="testGroq()">Test Groq</button><button type="button" onclick="testBinance()">Test Binance</button>')
            page=page.replace(b'async function testGroq()',b"async function testBinance(){try{await save();let r=await api('/api/test-binance');alert('Binance Demo API OK: '+r.message)}catch(e){alert(e.message)}}async function testGroq()")
            page=page.replace(b'<section class="panel"><h3>Live Logs</h3>',b'<section class="panel"><h3>Trade History <small id="historySummary"></small></h3><div style="overflow:auto"><table><thead><tr><th>Time</th><th>Symbol</th><th>Side</th><th>Entry</th><th>Qty</th><th>Gross PnL</th><th>Fees</th><th>Funding</th><th>Net</th><th>Reason</th></tr></thead><tbody id="history"><tr><td colspan="10">No closed trades yet</td></tr></tbody></table></div></section><section class="panel"><h3>Live Logs</h3>')
            # Keep the existing dashboard file unchanged while adding the history renderer.
            script=(b";let hs=s.history||[],wins=hs.filter(x=>Number(x.net_usdt)>0).length,net=hs.reduce((a,x)=>a+Number(x.net_usdt||0),0);document.getElementById('historySummary').textContent=hs.length?`${hs.length} trades | ${(wins/hs.length*100).toFixed(1)}% win | ${net>=0?'+':''}$${net.toFixed(2)} net`:'';document.getElementById('history').innerHTML=hs.length?hs.slice().reverse().map(x=>`<tr><td>${String(x.time||'').replace('T',' ')}</td><td>${x.symbol||''}</td><td>${x.side||''}</td><td>${Number(x.entry||0).toPrecision(8)}</td><td>${Number(x.quantity||0)}</td><td>${Number(x.realized_usdt||0)>=0?'+':''}$${Number(x.realized_usdt||0).toFixed(3)}</td><td>$${Number(x.fees_usdt||0).toFixed(4)}</td><td>$${Number(x.funding_usdt||0).toFixed(4)}</td><td>${Number(x.net_usdt||0)>=0?'+':''}$${Number(x.net_usdt||0).toFixed(3)}</td><td>${x.reason||''}</td></tr>`).join(''):'<tr><td colspan=\"10\">No closed trades yet</td></tr>'")
            # Insert rendering at the end of refresh(), immediately before its closing brace.
            js_anchor=b"'<tr><td colspan=\"9\">No open positions</td></tr>'}refresh();setInterval(refresh,2000)"
            if js_anchor in page: page=page.replace(js_anchor,js_anchor[:-len(b'}refresh();setInterval(refresh,2000)')]+script+b"}refresh();setInterval(refresh,2000)",1)
            return self.send(200,page,'text/html; charset=utf-8')
        if self.path=='/api/status':
            bal=0
            if cfg['BINANCE_API_KEY'] and cfg['BINANCE_SECRET_KEY']:
                try: bal=account_balance(Binance())
                except Exception: pass
            open_pnl=sum(float(p.get('open_pnl_usdt',0)) for p in positions.values())
            base=float(cfg.get('INITIAL_BALANCE_USDT',33)); target=float(cfg.get('TARGET_BALANCE_USDT',100)); equity=base+realized_net+open_pnl
            progress=max(0,min(100,(equity-base)/max(0.01,target-base)*100))
            return self.send(200,{'running':running,'logs':logs[-160:],'positions':list(positions.values()),'history':history[-100:],'config':{k:('********' if 'KEY' in k and v else v) for k,v in cfg.items()},'balance':bal,'open_pnl':open_pnl,'realized_pnl':realized_net,'bot_equity':equity,'initial_balance':base,'target_balance':target,'progress_pct':progress,'groq_key_found':bool(cfg['GROQ_API_KEY'])})
        self.send(404,{})
    def do_POST(self):
        global cfg,running,worker
        try: d=json.loads(self.rfile.read(int(self.headers.get('Content-Length',0))) or b'{}')
        except Exception: return self.send(400,{'error':'Invalid JSON'})
        if self.path=='/api/config':
            for k in DEFAULT:
                if k in d and not (k.endswith('_KEY') and d[k] in ('********','')): cfg[k]=str(d[k]).strip() if k.endswith('_KEY') else str(d[k])
            try: save_secrets()
            except Exception as e: return self.send(500,{'error':'Could not securely save API keys: '+str(e)[:160]})
            return self.send(200,{'ok':True})
        if self.path=='/api/close-all':
            if not cfg['USE_TESTNET'].lower()=='true': return self.send(403,{'error':'Close-all safety route is testnet-only.'})
            if not cfg['BINANCE_API_KEY'] or not cfg['BINANCE_SECRET_KEY']: return self.send(400,{'error':'Enter Binance Testnet API keys first.'})
            stop_event.set(); b=Binance(); closed=[]; failures=[]
            try:
                rows=b.signed('/fapi/v2/positionRisk')
                for row in rows:
                    amt=float(row.get('positionAmt',0)); sym=row.get('symbol','')
                    if not sym or amt==0: continue
                    try:
                        b.signed('/fapi/v1/order',{'symbol':sym,'side':'SELL' if amt>0 else 'BUY','type':'MARKET','quantity':signed_float(abs(amt)),'reduceOnly':'true'},'POST')
                        closed.append(sym); log(f'EMERGENCY CLOSE ALL: {sym} market-reduced {abs(amt)}')
                    except Exception as e: failures.append(f'{sym}: {e}')
                for sym in set([x.get('symbol') for x in rows if x.get('symbol')]):
                    try: b.signed('/fapi/v1/allOpenOrders',{'symbol':sym},'DELETE')
                    except Exception: pass
                    try: b.signed('/fapi/v1/algoOpenOrders',{'symbol':sym},'DELETE')
                    except Exception: pass
                positions.clear(); running=False
                return self.send(200 if not failures else 207,{'ok':not failures,'closed':closed,'failures':failures})
            except Exception as e: return self.send(500,{'error':str(e)})
        if self.path=='/api/start':
            if running: return self.send(200,{'ok':True})
            cfg['GROQ_API_KEY']=load_groq_key() or cfg.get('GROQ_API_KEY','')
            if not all(cfg[k] for k in ('BINANCE_API_KEY','BINANCE_SECRET_KEY','GROQ_API_KEY')): return self.send(400,{'error':'Binance keys required; GroqApi.txt key was not found.'})
            stop_event.clear(); running=True; worker=threading.Thread(target=run_bot,daemon=True); worker.start(); return self.send(200,{'ok':True})
        if self.path=='/api/stop': stop_event.set(); return self.send(200,{'ok':True})
        if self.path=='/api/test-groq':
            try: out=ai_signal('BTCUSDT',{'price':1,'ema20':1,'ema50':1,'rsi':55,'macd':0.1,'signal':0,'volratio':1.3,'atr_pct':0.4,'candidate':'LONG','trend15m':True,'trend1h':True,'spread_pct':0.02}); return self.send(200,{'ok':True,'result':out})
            except Exception as e: return self.send(400,{'error':str(e)})
        if self.path=='/api/test-binance':
            if not cfg['BINANCE_API_KEY'] or not cfg['BINANCE_SECRET_KEY']: return self.send(400,{'error':'Dashboard mein matching Binance Futures Demo HMAC key aur secret paste karke Save karein.'})
            try:
                b=Binance(); rows=b.signed('/fapi/v2/balance'); usdt=next((x for x in rows if x.get('asset')=='USDT'),None)
                return self.send(200,{'ok':True,'message':'Read-only signed balance check successful. No order was placed.','balance_available':usdt is not None})
            except Exception as e:
                msg=str(e)
                if '-1022' in msg: msg='Signature rejected. Create a fresh HMAC_SHA256 key pair in Binance Futures Demo API Management; paste that matching pair here and Save. Do not use a live or legacy Testnet key.'
                return self.send(400,{'error':msg[:240]})
        self.send(404,{})

if __name__=='__main__':
    host=env_get('BOT_HOST','127.0.0.1'); port=int(env_get('BOT_PORT','7860'))
    headless=('--headless' in sys.argv) or env_bool('HEADLESS',False) or (not IS_WINDOWS and not (os.environ.get('DISPLAY') or os.environ.get('WAYLAND_DISPLAY')))
    autostart=('--autostart' in sys.argv) or env_bool('AUTO_START',False)
    print(f'Dashboard http://{host}:{port}',flush=True)
    if not headless: threading.Timer(1,lambda:webbrowser.open(f'http://{host}:{port}')).start()
    if autostart:
        if all(cfg[k] for k in ('BINANCE_API_KEY','BINANCE_SECRET_KEY','GROQ_API_KEY')):
            stop_event.clear(); running=True; worker=threading.Thread(target=run_bot,daemon=True); worker.start()
            log('Auto-start enabled: bot worker started.')
        else:
            log('Auto-start skipped: missing BINANCE_API_KEY, BINANCE_SECRET_KEY, or GROQ_API_KEY.')
    server=ThreadingHTTPServer((host,port),Handler)
    def handle_signal(signum,frame):
        stop_event.set()
        threading.Thread(target=server.shutdown,daemon=True).start()
    if hasattr(signal,'SIGTERM'): signal.signal(signal.SIGTERM,handle_signal)
    try: server.serve_forever()
    except KeyboardInterrupt: stop_event.set()
    finally:
        if worker and worker.is_alive(): worker.join(3)
        server.server_close()

