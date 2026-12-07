"""Isolated Ubuntu Package prefetch diagnostic: default safe offline unit tests."""
import concurrent.futures
import json
import os
import re
import shlex
import subprocess
import sys
import time
from pathlib import Path
from urllib.request import build_opener, HTTPRedirectHandler
from urllib.parse import unquote, urlsplit

from apt_parallel_fixture import parse_plan, stage_verified

class NoRedirects(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise ValueError("package redirect refused")

def records(s):
    for block in re.split(r'\n\s*\n',s):
        out={}
        for row in block.splitlines():
            if row[:1].isspace():
                continue
            k, sep, v=row.partition(': ')
            if sep:
                if k in out and out[k]!=v: raise ValueError("duplicate metadata field")
                out[k]=v
        if {'Filename','SHA256','Size'}<=out.keys():
            yield out

def signed_index(uris, loader):
    p={}
    for row in uris.splitlines():
        if not row.startswith("'"):continue
        u,name,*_=shlex.split(row)
        parts=name.split('_')
        if len(parts)<3 or not re.fullmatch(r'[a-z0-9][a-z0-9+.-]*',parts[0]):
            raise ValueError("unknown package name")
        key=unquote(urlsplit(u).path).removeprefix('/ubuntu/')
        available={(k['SHA256'],int(k['Size'])) for k in records(loader(parts[0])) if k['Filename']==key}
        if len(available)!=1:
            raise ValueError("APT index did not resolve one exact package")
        p[key]=available.pop()
    return p

def main(uris_file, output, concurrency):
    if concurrency not in (1,4):
        raise ValueError("comparison only permits one or four fetchers")
    forbidden=["GH_TOKEN","GITHUB_TOKEN","ADMIN_LAW_PREMIUM_SOURCE_KEY_B64","ADMIN_LAW_PREMIUM_MEDIA_KEY_B64"]
    if any(os.environ.get(k) for k in forbidden):
        raise ValueError("credential-bearing environment refused")
    t=time.monotonic()
    uris=Path(uris_file).read_text()
    idx=signed_index(uris,lambda p:subprocess.check_output(['apt-cache','show',p],text=True,timeout=12))
    plan=parse_plan(uris,idx)
    stage=Path(output)
    stage.mkdir(mode=0o700,exist_ok=False)
    def pull(item):
        with build_opener(NoRedirects()).open(item.url,timeout=25) as response:
            if response.status!=200 or response.geturl()!=item.url:
                raise ValueError("noncanonical response")
            stage_verified(item,response,stage)
    f=time.monotonic()
    with concurrent.futures.ThreadPoolExecutor(max_workers=concurrency) as e:
        list(e.map(pull,plan))
    print(json.dumps({'workers':concurrency,'packages':len(plan),'bytes':sum(x.size for x in plan),'manifest_seconds':round(f-t,2),'download_seconds':round(time.monotonic()-f,2)},sort_keys=True))

if __name__=='__main__':
    if len(sys.argv)!=4:raise SystemExit('pass authorized local apt URI plan, new output directory, and concurrency 1 or 4')
    main(sys.argv[1],sys.argv[2],int(sys.argv[3]))
