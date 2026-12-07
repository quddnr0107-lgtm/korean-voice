"""Offline-tested manifest validator for a future isolated Ubuntu apt prefetch canary.

Not used by production workflows. Reuse only files matched to an authenticated,
fresh APT Packages index. The normal APT install remains the final verifier.
"""
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from urllib.parse import urlsplit, unquote
import hashlib
import os
import re
import tempfile
import shlex
import unittest

HOSTS = frozenset({"azure.archive.ubuntu.com", "archive.ubuntu.com", "security.ubuntu.com"})
FILENAME = re.compile(r"[-+.~%:_a-zA-Z0-9]+\.deb\Z")
SHA256 = re.compile(r"[0-9a-f]{64}\Z")

@dataclass(frozen=True)
class Package:
    url: str
    filename: str
    size: int
    sha256: str


def parse_plan(uris, authenticated_index, *, max_packages=140, max_bytes=160_000_000):
    """Index keys are exact ASCII/decoded paths after '/ubuntu/'."""
    result = []
    filenames = set()
    signed_paths = set()
    for line in uris.splitlines():
        if not line.startswith("'"):
            continue
        parts = shlex.split(line)
        if len(parts) < 3:
            raise ValueError("malformed URI record")
        uri, basename, size = parts[:3]
        u = urlsplit(uri)
        if (u.scheme not in ('http','https') or u.hostname not in HOSTS or
                u.netloc != u.hostname or u.query or u.fragment):
            raise ValueError("non-Ubuntu or noncanonical download source")
        key = unquote(u.path, errors='strict').removeprefix('/ubuntu/')
        if (not u.path.startswith('/ubuntu/pool/') or not key.startswith('pool/') or
                any(part in ('', '.', '..') for part in key.split('/')) or
                not FILENAME.fullmatch(basename) or not FILENAME.fullmatch(PurePosixPath(key).name)):
            raise ValueError("noncanonical package path")
        if basename in filenames or key in signed_paths:
            raise ValueError("duplicate apt package")
        if not size.isdecimal():
            raise ValueError("invalid size")
        sha, exact_size = authenticated_index.get(key, ('',0))
        if (not SHA256.fullmatch(sha) or type(exact_size) is not int or
                not (0 < exact_size <= max_bytes and exact_size==int(size))):
            raise ValueError("missing or mismatched signed package metadata")
        signed_paths.add(key);filenames.add(basename)
        result.append(Package(u._replace(scheme='https').geturl(),basename,exact_size,sha))
    if not (1<=len(result)<=max_packages) or sum(x.size for x in result)>max_bytes:
        raise ValueError("invalid package count or byte budget")
    return tuple(result)

def stage_verified(package, stream, stage):
    """Stage one exact-size, SHA-256-verified stream; no extraction or execution."""
    stage=Path(stage)
    if not stage.is_dir() or stage.is_symlink() or not FILENAME.fullmatch(package.filename):
        raise ValueError("unexpected package staging path")
    target=stage/package.filename
    if target.exists() or target.is_symlink():
        raise ValueError("refuse to replace an existing package")
    temp=None
    try:
        with tempfile.NamedTemporaryFile(dir=stage,prefix='.prefetch.',delete=False) as f:
            temp=Path(f.name)
            h=hashlib.sha256()
            remaining=package.size
            while remaining:
                b=stream.read(min(remaining,1024*1024))
                if not b or len(b)>remaining:
                    raise ValueError("partial or oversized package")
                f.write(b);h.update(b);remaining-=len(b)
            if stream.read(1) or h.hexdigest()!=package.sha256:
                raise ValueError("package digest or size mismatch")
            f.flush();os.fsync(f.fileno())
        os.link(temp,target,follow_symlinks=False)
        return target
    finally:
        if temp is not None:
            temp.unlink(missing_ok=True)

class Fixture(unittest.TestCase):
    key='pool/universe/f/ffmpeg/ffmpeg_6.1.1-3ubuntu5_amd64.deb'
    sha='a'*64
    line=f"'http://azure.archive.ubuntu.com/ubuntu/{key}' ffmpeg_6.1.1-3ubuntu5_amd64.deb 18 MD5Sum:"+'e'*32
    def test_valid(self):
        out=parse_plan('Normal APT informational line\n'+self.line,{self.key:(self.sha,18)})
        self.assertTrue(out[0].url.startswith('https://'))
        self.assertEqual(out[0].sha256,self.sha)
    def test_bad_inputs(self):
        for line,idx in [
            (self.line.replace('azure.archive.ubuntu.com','example.org'),{self.key:(self.sha,18)}),
            (self.line.replace('azure.archive.ubuntu.com','bad@azure.archive.ubuntu.com'),{self.key:(self.sha,18)}),
            (self.line.replace('/ffmpeg/','/%2e%2e/'),{self.key:(self.sha,18)}),
            (self.line.replace('ffmpeg_6.1.1-3ubuntu5_amd64.deb 18','../write.deb 18'),{self.key:(self.sha,18)}),
            (self.line,{self.key:('e'*32,18)}),
            (self.line,{self.key:(self.sha,19)}),
            (self.line,{}),
            (self.line+'\n'+self.line,{self.key:(self.sha,18)}),
        ]:
            with self.subTest(line=line), self.assertRaises(ValueError):
                parse_plan(line,idx)
    def test_stream_does_not_publish_corrupt_or_truncated_package(self):
        from io import BytesIO
        b=b'authenticated fixture'
        pkg=Package('https://archive.ubuntu.com/unused','one.deb',len(b),hashlib.sha256(b).hexdigest())
        with tempfile.TemporaryDirectory() as d:
            for bad in (b[:-1],b+b'z',b.replace(b'a',b'x',1)):
                with self.assertRaises(ValueError):
                    stage_verified(pkg,BytesIO(bad),d)
                self.assertFalse(list(Path(d).iterdir()))
            self.assertEqual(stage_verified(pkg,BytesIO(b),d).read_bytes(),b)
            with self.assertRaises(ValueError):
                stage_verified(pkg,BytesIO(b),d)

    def test_budget(self):
        with self.assertRaises(ValueError):
            parse_plan(self.line,{self.key:(self.sha,18)},max_bytes=17)

if __name__=='__main__': unittest.main()
