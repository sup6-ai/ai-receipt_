"""Loopback-only trace relay. No prompt requests, no logs or metrics forwarded.
A random local capability path guards ingestion; upstream token comes from the device vault.
The parent extension owns this process via its stdin pipe.
"""
import http.server, threading, urllib.request, urllib.error, hmac, sys
from client import load, validate_url
MAX=16_000_000

class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self,*a,**k):return None

class Server(http.server.ThreadingHTTPServer):
    daemon_threads=True
    allow_reuse_address=False
    def __init__(self,port,key,sanitize=False):
        self.key=key;self.sanitize=sanitize;self.slots=threading.BoundedSemaphore(8)
        super().__init__(('127.0.0.1',port),Handler)
    def process_request(self,request,client_address):
        if not self.slots.acquire(False):self.shutdown_request(request);return
        try:super().process_request(request,client_address)
        except Exception:self.slots.release();raise
    def process_request_thread(self,*a):
        try:super().process_request_thread(*a)
        finally:self.slots.release()

class Handler(http.server.BaseHTTPRequestHandler):
    def setup(self):super().setup();self.connection.settimeout(15)
    def log_message(self,*args):pass # paths contain the local capability; never log them
    def reply(self,status,body=b'',ctype='application/json'):
        self.send_response(status);self.send_header('Content-Type',ctype);self.send_header('Content-Length',str(len(body)));self.send_header('Cache-Control','no-store');self.end_headers();self.wfile.write(body)
    def allowed(self,suffixes):
        if self.headers.get('Origin') or self.headers.get('Host')!=f'127.0.0.1:{self.server.server_port}':return False
        return any(hmac.compare_digest(self.path,'/'+self.server.key+suffix) for suffix in suffixes)
    def do_GET(self):
        if not self.allowed(['/health']):return self.reply(404)
        try:
            cfg=load()
            if not hmac.compare_digest(cfg.get('relay_key',''),self.server.key):return self.reply(410)
            self.reply(200,b'{"relay":"ai-receipt"}')
        except Exception:self.reply(503)
    def do_POST(self):
        if not self.allowed(['','/v1/traces','/v1/traces/v1/traces']):return self.reply(404)
        ctype=self.headers.get('Content-Type','').split(';',1)[0].strip().lower();encoding=self.headers.get('Content-Encoding','identity').lower()
        if ctype not in ('application/json','application/x-protobuf','application/protobuf') or encoding not in ('identity','gzip'):return self.reply(415)
        if self.headers.get('Transfer-Encoding'):return self.reply(411)
        try:n=int(self.headers.get('Content-Length','-1'))
        except ValueError:return self.reply(400)
        if n<0 or n>MAX:return self.reply(413)
        try:
            cfg=load()
            if not hmac.compare_digest(cfg.get('relay_key',''),self.server.key):return self.reply(410)
            payload=self.rfile.read(n)
            if len(payload)!=n:return self.reply(400)
            original_ctype=ctype
            if self.server.sanitize:
                try:
                    from trace_privacy import clean
                    payload=clean(payload,ctype,encoding)
                except ImportError:return self.reply(415)
                except Exception:return self.reply(400)
                ctype='application/json';encoding='identity'
            headers={'Authorization':'Bearer '+cfg['token'],'Content-Type':ctype}
            if encoding=='gzip':headers['Content-Encoding']='gzip'
            req=urllib.request.Request(validate_url(cfg['url'])+'/v1/traces',data=payload,headers=headers,method='POST')
            with urllib.request.build_opener(NoRedirect()).open(req,timeout=12) as resp:
                if self.server.sanitize and original_ctype!='application/json' and resp.status==200:
                    self.reply(200,b'','application/x-protobuf')
                else:self.reply(resp.status,resp.read(1_000_000),resp.headers.get('Content-Type','application/json'))
        except urllib.error.HTTPError as e:self.reply(e.code if e.code in (400,401,403,413,429,503) else 502)
        except Exception:self.reply(502)

def run():
    cfg=load();server=Server(cfg['relay_port'],cfg['relay_key'])
    def parent():
        sys.stdin.buffer.read();server.shutdown()
    threading.Thread(target=parent,daemon=True).start()
    try:server.serve_forever(poll_interval=.5)
    finally:server.server_close()
if __name__=='__main__':
    run()
