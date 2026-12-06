# -*- coding: utf-8 -*-
"""修订版HTTP服务：单飞刷新、原子快照、无公开堆栈。"""
import os
import time
import threading
from datetime import datetime
from flask import Flask, jsonify, request, send_from_directory, Response
import sources
import scoring
import source_registry

ROOT=os.path.dirname(os.path.abspath(__file__))
STATIC=os.path.join(ROOT,"static")
app=Flask(__name__,static_folder=None)
app.config['MAX_CONTENT_LENGTH']=16384
_snapshot={"ts":0,"payload":None}
_macro={"last":None,"running":False}
_state_lock=threading.RLock()
_snapshot_lock=threading.Lock()
_refresh_lock=threading.Lock()
SNAPSHOT_TTL=25
MACRO_INTERVAL=900
REFRESH_HARD_TIMEOUT=600   # 单轮刷新硬超时：超时释放单飞锁，避免 macro_running 永久为 true


def stamp(): return datetime.now().astimezone().isoformat()


def _build():
    payload=scoring.build_all(sources.collect_all(realtime_only=True))
    payload["server_ts"]=stamp()
    with _state_lock: payload["macro"]=_macro["last"]
    return payload


def _refresh_once():
    if not _refresh_lock.acquire(blocking=False): return False
    try:
        with _state_lock:
            _macro["running"]=True
            _macro["started_at"]=time.time()
        box={}
        def work():
            try: box["r"]=sources.refresh_macro()
            except Exception as exc:
                app.logger.exception("宏观刷新失败")
                box["e"]=exc
        worker=threading.Thread(target=work,daemon=True)
        worker.start()
        worker.join(REFRESH_HARD_TIMEOUT)
        if worker.is_alive():
            # 兜底：内部各源已设超时，正常不会走到这里；仍卡住则释放单飞锁，让下一轮可继续
            result={"error":"刷新超时 %ss，已释放单飞锁（后台线程仍在收尾）"%REFRESH_HARD_TIMEOUT,
                    "at":stamp(),"status":"timeout"}
            app.logger.warning(result["error"])
        elif "e" in box:
            result={"error":str(box["e"])[:160],"at":stamp()}
        else:
            result=box.get("r") or {"error":"刷新无返回","at":stamp()}
        with _state_lock: _macro["last"]=result
    finally:
        with _state_lock: _macro["running"]=False
        # 与快照建造同一个锁，避免刷新结束后被旧快照覆盖
        with _snapshot_lock: _snapshot["ts"]=0
        _refresh_lock.release()
    return True


def _macro_worker():
    time.sleep(3)
    while True:
        _refresh_once()
        time.sleep(MACRO_INTERVAL)


if os.environ.get("DISABLE_BACKGROUND_REFRESH")!="1":
    threading.Thread(target=_macro_worker,daemon=True).start()


@app.after_request
def no_cache(resp):
    resp.headers["Cache-Control"]="no-store"
    resp.headers["X-Content-Type-Options"]="nosniff"
    return resp


@app.get("/")
def index(): return send_from_directory(STATIC,"index.html")


@app.get("/<path:p>")
def static_files(p): return send_from_directory(STATIC,p)


def get_snapshot(force=False):
    with _snapshot_lock:
        now=time.time()
        if not force and _snapshot["payload"] is not None and now-_snapshot["ts"]<SNAPSHOT_TTL:
            return _snapshot["payload"],True
        payload=_build()
        _snapshot.update(payload=payload,ts=time.time())
        return payload,False


@app.get("/api/snapshot")
def api_snapshot():
    try:
        payload,hit=get_snapshot(request.args.get("f")=="1")
        return jsonify(ok=True,cached=hit,data=payload)
    except Exception:
        app.logger.exception("生成快照失败")
        return jsonify(ok=False,error="生成快照失败，数据保留至下次成功刷新；请检查服务日志"),500


@app.post("/api/scenario")
def api_scenario():
    try:
        body=request.get_json(silent=True)
        if not isinstance(body,dict) or not isinstance(body.get("probs",{}),dict): raise ValueError("请求必须含权重对象")
        probs=body.get("probs",{})
        # 先验证非法权重，避免无意义触发网络行情请求
        scoring.scenario_weighted(probs)
        payload,_=get_snapshot()
        result=scoring.scenario_weighted(probs,payload["indicators"].get("gold"))
        return jsonify(ok=True,data=result)
    except (ValueError,TypeError) as exc:
        return jsonify(ok=False,error=str(exc)),400


@app.get("/api/health")
def api_health():
    with _state_lock: macro=dict(_macro)
    states={}
    for label,key in {"TradingView":"tradingview","FRED":"fred","CFTC":"cftc","Treasury收益率":"ust_yields",
                      "BLS":"bls","媒体目录":"media_registry","六交易日历史":"daily_history","FOMC":"fed_policy","SPDR":"spdr_official"}.items():
        h=sources._cache_get(key) or {}
        age=time.time()-h.get("_ts",0)
        status=h.get("status","pending")
        if h and status=="ok" and age>172800: status="stale"
        if key=="spdr_official" and not source_registry.spdr_enabled() and os.environ.get("SPDR_REDISTRIBUTION_ALLOWED")!="1": status="license_required"
        if key=="media_registry": h.pop("catalog", None)
        states[label]={"status":status,"asof":h.get("asof"),"last_fetch_ts":h.get("_ts")}
    return jsonify(ok=True,time=stamp(),macro=macro["last"],macro_running=macro["running"],sources=states)


@app.post("/api/refresh")
def api_refresh():
    if _refresh_lock.locked(): return jsonify(ok=True,msg="刷新任务进行中")
    threading.Thread(target=_refresh_once,daemon=True).start()
    return jsonify(ok=True,msg="已触发单飞宏观刷新")


@app.get("/api/stream")
def api_stream():
    def gen():
        while True:
            import json
            try:
                p,_=get_snapshot(); i=p["indicators"]
                d={"t":stamp(),"gold":i.get("gold"),"score":p["score"].get("total"),"level":p["alerts"]["level"]}
                yield "data: "+json.dumps(d,ensure_ascii=False,allow_nan=False)+"\n\n"
            except Exception: yield 'data: {"err":1}\n\n'
            time.sleep(15)
    return Response(gen(),mimetype="text/event-stream")


if __name__=="__main__":
    import sys
    port=int(os.environ.get("PORT") or (sys.argv[1] if len(sys.argv)>1 else 8091))
    app.run(host="0.0.0.0",port=port,debug=False,threaded=True)
