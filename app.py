"""Local course assistant. Optional public enrollment feed, no scheduled scans."""
import sys

# Route diagnostics before importing any receiver, live runtime, HTTP server, or settings.
if __name__ == "__main__" and "--offline-replay" in sys.argv[1:]:
    if sys.argv[1] != "--offline-replay":
        print("Use app.py --offline-replay {demo,selfcheck,notice-audit,revision-audit,review-demo,transaction-demo,reminder-preview,release-check} without service options", file=sys.stderr)
        raise SystemExit(2)
    import runpy
    from pathlib import Path
    replay = runpy.run_path(str(Path(__file__).resolve().parent / "tools" / "replay_cli.py"))
    raise SystemExit(replay["main"](sys.argv[2:]))

import argparse
import hmac
import json
import logging
from logging.handlers import RotatingFileHandler
import os
import socket
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from coursehub.runtime import HERE, Runtime, dump

PORT=18476

class Handler(BaseHTTPRequestHandler):
    protocol_version='HTTP/1.1'
    def log_message(self,*args):pass

    def allowed(self):
        host='127.0.0.1:'+str(self.server.server_port)
        origin=self.headers.get('Origin')
        return (self.headers.get('Host')==host and origin in (None,'http://'+host)
                and self.headers.get('Sec-Fetch-Site') not in ('cross-site','same-site')
                or self.path.split('?',1)[0]=='/' and self.command=='GET' and self.headers.get('Host')==host)

    def headers_for(self,status,mime):
        self.send_response(status)
        self.send_header('Content-Type',mime)
        self.send_header('X-Content-Type-Options','nosniff')
        self.send_header('X-Frame-Options','DENY')
        self.send_header('Referrer-Policy','no-referrer')
        self.send_header('Cache-Control','no-store')
        self.send_header('Content-Security-Policy',
            "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; frame-ancestors 'none'; object-src 'none'; base-uri 'none'; form-action 'self'")

    def respond(self,data,status=200,mime='application/json; charset=utf-8'):
        body=data if isinstance(data,bytes) else dump(data).encode()
        self.headers_for(status,mime)
        self.send_header('Content-Length',str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if not self.allowed():return self.respond({},403)
        rt=self.server.runtime
        if self.path=='/api/state':return self.respond(rt.state())
        if self.path=='/api/events':
            self.headers_for(200,'text/event-stream')
            self.send_header('Connection','close')
            self.end_headers()
            self.close_connection=True
            version=rt.revision
            try:
                self.wfile.write(b': ready\n\n')
                while rt.active:
                    with rt.changes:
                        rt.changes.wait_for(lambda: rt.revision!=version or not rt.active,timeout=75)
                        buf=b'data: refresh\n\n' if rt.revision!=version else b': keepalive\n\n'
                        version=rt.revision
                    self.wfile.write(buf)
            except OSError:pass
            return
        assets={'/':('index.html','text/html'),'/app.js':('app.js','text/javascript'),'/style.css':('style.css','text/css')}
        asset=self.path.split('?',1)[0]
        if asset in assets:
            name,mime=assets[asset]
            return self.respond((HERE/'ui'/name).read_bytes(),200,mime+'; charset=utf-8')
        self.respond({},404)

    def do_POST(self):
        self.close_connection=True
        rt=self.server.runtime
        bridge=self.path=='/onebot/event'
        if not self.allowed():return self.respond({},403)
        if bridge:
            auth=self.headers.get('Authorization','')
            if not rt.key or not hmac.compare_digest(auth.encode(),('Bearer '+rt.key).encode()):
                return self.respond({},403)
        elif self.headers.get('X-Course-Hub')!='1' or not self.path.startswith('/api/'):
            return self.respond({},403)
        try:
            length=int(self.headers.get('Content-Length','0'))
            if not 0<length<=512000:return self.respond({},413)
            obj=json.loads(self.rfile.read(length))
            if not isinstance(obj,dict):raise ValueError()
            if bridge:
                rt.onebot(obj)
                return self.respond({})
            msg=rt.action(self.path[5:],obj)
            self.respond(dict(ok=True,message=msg))
        except (ValueError,KeyError,TypeError,OSError,AttributeError) as exc:
            logging.warning('request %s',type(exc).__name__)
            msg=str(exc) if type(exc)==ValueError and str(exc) and ord(str(exc)[0])>127 else "请检查输入、文件权限或日期格式"
            self.respond(dict(ok=False,message=msg),400)
        except Exception as exc:
            logging.error('action %s',type(exc).__name__)
            self.respond(dict(ok=False,message='操作未完成，请查看本机运行日志'),500)

class Server(ThreadingHTTPServer):
    allow_reuse_address=False
    def server_bind(self):
        if os.name=='nt':self.socket.setsockopt(socket.SOL_SOCKET,socket.SO_EXCLUSIVEADDRUSE,1)
        super().server_bind()
    def handle_error(self,*args):
        if not isinstance(sys.exc_info()[1],OSError):logging.error('http %s',sys.exc_info()[0].__name__)

def run():
    parser=argparse.ArgumentParser()
    parser.add_argument('--data',type=Path,default=HERE/'data')
    parser.add_argument('--port',type=int,default=PORT)
    args=parser.parse_args()
    args.data.mkdir(exist_ok=True,parents=True)
    logging.basicConfig(level=logging.INFO,format='%(asctime)s %(levelname)s %(message)s',
        handlers=[RotatingFileHandler(args.data/'run.log',maxBytes=512000,backupCount=2,encoding='utf-8')])
    try:
        http=Server(('127.0.0.1',args.port),Handler)
    except OSError:
        logging.warning('port in use; duplicate startup skipped')
        return
    try:
        rt=http.runtime=Runtime(args.data)
        rt.start()
        logging.info('ready pid=%d',os.getpid())
        http.serve_forever()
    finally:
        http.server_close()
        if hasattr(http,'runtime'):http.runtime.close()

if __name__=='__main__':
    try:run()
    except Exception as exc:
        logging.error('startup error %s',type(exc).__name__)
        raise
