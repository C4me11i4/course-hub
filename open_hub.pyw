"""Run by the user from the course shortcut, never by login startup."""
from pathlib import Path
import json
import os
import subprocess
import sys
import time
from urllib.request import build_opener, ProxyHandler

base=Path(__file__).resolve().parent
address='http://127.0.0.1:18476/'
client=build_opener(ProxyHandler({}))
def ready():
    try:
        with client.open(address+'api/state',timeout=1.5) as response:
            result=json.load(response)
            return all(k in result for k in ('tasks','files','health','settings'))
    except (OSError,ValueError):
        return False

if not ready():
    app=subprocess.Popen([sys.executable,'-B','-X','utf8',str(base/'app.py')],
                         creationflags=subprocess.CREATE_NO_WINDOW,cwd=base)
    try:
        app.wait(timeout=1.5)
    except subprocess.TimeoutExpired:
        pass
if ready():os.startfile(address)
else:os.startfile(str(base/'data'/'run.log'))
