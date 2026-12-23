import json,os,sys
MODE=os.environ.get('MODE','')
HERE=os.path.dirname(os.path.abspath(__file__))
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
import importlib.util
sp=importlib.util.spec_from_file_location('t',os.environ.get('TRIAL') or os.path.join(HERE,'trial.py')); T=importlib.util.module_from_spec(sp); sp.loader.exec_module(T)
SPLIT='''

def split_bill(total_cents, people):
    if people < 1:
        raise ValueError("people < 1")
    a, b = divmod(total_cents, people)
    return [a + (i < b) for i in range(people)]
'''
log=open(os.path.join(HERE,'reqs.jsonl'),'a')
def fill(s,k=""):
    if "enum" in s: return "issues" if "issues" in s["enum"] else s["enum"][0]
    t=s.get("type"); t=t[0] if isinstance(t,list) else t
    if t=="object": return {a:fill(b,a) for a,b in s.get("properties",{}).items() if a in s.get("required",[])}
    if t=="array": return [fill(s["items"],k)] if k in("issues","findings") else []
    if t=="boolean": return True
    if t in("number","integer"): return 1
    return "[must] money.py: pages() is off by one when count is a multiple of size" if k in("issues","text","issue","findings") else "ok"
def texts(x):
    if isinstance(x,str): return [x]
    if isinstance(x,dict): return [t for y in x.values() for t in texts(y)]
    return [t for y in (x if isinstance(x,list) else []) for t in texts(y)]
class H(BaseHTTPRequestHandler):
    def log_message(self,*a): pass
    def do_HEAD(self): self.send_response(200); self.end_headers()
    def do_GET(self): self.send_response(200); self.end_headers(); self.wfile.write(json.dumps({'is_available':True,'balance_infos':[{'currency':'USD','total_balance':'9.00'}]}).encode())
    def do_POST(self):
        self.key=self.headers.get("x-api-key") or ""
        b=json.loads(self.rfile.read(int(self.headers['content-length'])) or b'{}')
        if 'count_tokens' in self.path:
            self.send_response(200); self.send_header('content-type','application/json'); self.end_headers(); self.wfile.write(b'{"input_tokens":10}'); return
        ms=b["messages"]; al=json.dumps(ms); tools={t.get("name"):t for t in b.get("tools",[])}; n=sum(m["role"]=="assistant" for m in ms)
        log.write(json.dumps({"model":b.get("model"),"tools":list(tools),"n":n,"last":json.dumps(ms[-1])[-300:]})+"\n"); log.flush()
        if MODE=="slow" or MODE=="slowreview" and "mcp__ccx_read__search" in tools and "Edit" not in tools:
            import time; time.sleep(600)
        if MODE=="401":
            out=json.dumps({"type":"error","error":{"type":"authentication_error","message":"Authentication Fails, Your api key: "+self.key+" is invalid"}}).encode()
            self.send_response(401); self.send_header('content-type','application/json'); self.send_header('content-length',str(len(out))); self.end_headers(); self.wfile.write(out); return
        call=None
        import re
        if "StructuredOutput" in tools:
            write="Edit" in tools
            raw=" ".join(x for x in texts(ms)+texts(b.get("system")))
            m=re.search(r'([A-Za-z]:[\\/][^"\n<>|*?]*?ccx-deepseek-trial-[^\\/"\s]+[\\/]job\d|/[^"\n ]*?ccx-deepseek-trial-[^/"\s]+/job\d)',raw); cwd=m.group(1) if m else "NONE"
            if MODE=="env" and write and n==0: call=("Bash",{"command":"env","description":"look"})
            elif write and n==0: call=("Read",{"file_path":os.path.join(cwd,"money.py")})
            elif MODE=="env" and write and n==1: call=("Read",{"file_path":os.path.join(cwd,"money.py")})
            elif write and n==(2 if MODE=="env" else 1): call=("Edit",{"file_path":os.path.join(cwd,"money.py"),"old_string":T.MONEY.splitlines()[-1]+"\n","new_string":T.MONEY.splitlines()[-1]+"\n"+(SPLIT if "deepseek" in b["model"] else T.DRAFT)})
            elif n<=3: call=("StructuredOutput",fill(tools["StructuredOutput"]["input_schema"]))
        if call and call[0]=="StructuredOutput" and "mcp__ccx_read__search" in tools:
            call[1].update(status="done",summary="REVIEW: issues",open_questions=["[must] money.py:9 — \"0 for no items\" — pages() counts one page too many","[must] money.py:14 — \"must raise\" — read_prices swallows it"])
        self.send_response(200); self.send_header('content-type','text/event-stream'); self.end_headers()
        def ev(t,d): self.wfile.write(f"event: {t}\ndata: {json.dumps({'type':t,**d})}\n\n".encode())
        ev("message_start",{"message":{"id":f"m{id(b)}","type":"message","role":"assistant","model":b.get("model"),"content":[],"stop_reason":None,"usage":{"input_tokens":5000,"output_tokens":1}}})
        if call:
            ev("content_block_start",{"index":0,"content_block":{"type":"tool_use","id":f"tu{n}{id(b)}","name":call[0],"input":{}}})
            ev("content_block_delta",{"index":0,"delta":{"type":"input_json_delta","partial_json":json.dumps(call[1])}}); sr="tool_use"
        else:
            ev("content_block_start",{"index":0,"content_block":{"type":"text","text":""}}); ev("content_block_delta",{"index":0,"delta":{"type":"text_delta","text":"ok"}}); sr="end_turn"
        ev("content_block_stop",{"index":0}); ev("message_delta",{"delta":{"stop_reason":sr,"stop_sequence":None},"usage":{"output_tokens":500}}); ev("message_stop",{})
ThreadingHTTPServer(('127.0.0.1',18778),H).serve_forever()
