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

from apt_parallel_fixture import HOSTS, parse_plan, stage_verified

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

def index_from_apt_sha256(uris):
    """Consume SHA256 explicitly emitted by APT after signed index refresh."""
    p={}
    for row in uris.splitlines():
        if not row.startswith("'"):continue
        parts=shlex.split(row)
        if len(parts)!=4:
            raise ValueError("unexpected APT URI record")
        url, name, size, check=parts
        if not size.isdecimal() or not re.fullmatch(r'SHA256:[0-9a-fA-F]{64}',check,re.I):
            raise ValueError("APT record did not supply SHA256")
        key=unquote(urlsplit(url).path,errors='strict').removeprefix('/ubuntu/')
        if key in p:raise ValueError("duplicate package URI")
        p[key]=(check.split(':',1)[1].lower(),int(size))
    return p

def select_allowed(uris):
    """Leave unsupported URI forms untouched for regular signed APT retrieval."""
    good=[]; skip={}
    for line in uris.splitlines():
        if not line.startswith("'"):continue
        p=shlex.split(line)
        if len(p)!=4:
            skip['record'] = skip.get('record',0)+1;continue
        u=urlsplit(p[0])
        reason=None
        if u.scheme not in ('http','https'):reason='scheme'
        elif u.hostname not in HOSTS:reason='host'
        elif u.netloc!=u.hostname or u.fragment or u.query:reason='uri_form'
        elif not re.fullmatch(r'SHA256:[0-9a-fA-F]{64}',p[3],re.I):reason='hash_form'
        if reason:skip[reason]=skip.get(reason,0)+1
        else:good.append(line)
    return '\n'.join(good),skip

def main(uris_file, output, concurrency):
    if concurrency not in (1,4):
        raise ValueError("comparison only permits one or four fetchers")
    forbidden=["GH_TOKEN","GITHUB_TOKEN","ADMIN_LAW_PREMIUM_SOURCE_KEY_B64","ADMIN_LAW_PREMIUM_MEDIA_KEY_B64"]
    if any(os.environ.get(k) for k in forbidden):
        raise ValueError("credential-bearing environment refused")
    t=time.monotonic()
    uris=Path(uris_file).read_text()
    eligible,skipped=select_allowed(uris)
    idx=index_from_apt_sha256(eligible)
    plan=parse_plan(eligible,idx)
    stage=Path(output)
    stage.mkdir(mode=0o700,exist_ok=False)
    def pull(item):
        with build_opener(NoRedirects()).open(item.url,timeout=25) as response:
            if response.status!=200 or response.geturl()!=item.url:
                raise ValueError("noncanonical response")
            stage_verified(item,response,stage).chmod(0o644)
    f=time.monotonic()
    with concurrent.futures.ThreadPoolExecutor(max_workers=concurrency) as e:
        list(e.map(pull,plan))
    print(json.dumps({'workers':concurrency,'packages':len(plan),'bytes':sum(x.size for x in plan),'manifest_seconds':round(f-t,2),'download_seconds':round(time.monotonic()-f,2),'left_for_native_apt':skipped},sort_keys=True))

if __name__=='__main__':
    if len(sys.argv)!=4:raise SystemExit('pass authorized local apt URI plan, new output directory, and concurrency 1 or 4')
    main(sys.argv[1],sys.argv[2],int(sys.argv[3]))
