"""Render one digest-bound excerpt in an offline process and return an owner envelope."""
import base64
import hashlib
import io
import json
import os
from pathlib import Path
import sys
import tempfile
import wave
import zipfile

LESSON = "MS-022"
BRANCH = "review/bora-ms022-sealed-20261211"
WORKFLOW = ".github/workflows/ms022-owner-trial.yml"
ROOT = Path(__file__).resolve().parents[1]
SOURCE = "39a2a94f533eb90d60620a8661f405f3128cb829e409ad8d7dad628ec6e1841f"
LINE = "5e1bfa3f4f4116fecc509ff963787ad47726ce7733cdb0cbffed8566d69b5bfb"
EXCERPT = "82c3c492b30eeb624a77eec5291d4052776bf5b15a958c8957b8ddce09eb52ec"
INPUT_CIPHER = "74914dfb288262d9ef831289dfdcd47e667878057ec80efcf47076cbdc02da1a"
CONTEXT = b"owner-preview/MS-022/v1"
BINDING = {'cipher': 'GimRkLq8T9R6seolxYdMFfR/IkZ8L/l9dOZxqZVMN+O3aqsAByWiZTghatSLUqbh4JcO6dMJ2I3kwO20ke0nXmUaJqZET3DiY0vTbrxTAnXZfsRTJjYJ7Ag7nM2sqq+se6un09HJfzO5nAbyW2/LMWMfmnSHhAS/uhK2Cc5HVLQ++5VW4BXHEqpj8tDg8j03HrzJbEl3WnUE6g8YqHU3i2h/kd+pC0SfT+77dMvIVdTyqL/KSOX/o/5Fa466mY0VBsNUCxcRoyTiwnXJfhxuqlt1Ic3QJVG5FNIoax5m3q2nD3p8AhboOuB9hfUD6mMX5ZQtBni13q/jSwD6yIvoWp8GZFW13FiD1p2Oy0v60+nATBDdttuXElaIiAN2aV3X1VAfeX2nDmSWUq6TObrVwW9IOoQxY0eeXJdrnBw9bpZVzxgHCxGBgsaVZQgYcYcRAYg54TDDXjN5EQd87JAKv4Py2gD8/ob8QQSkxEYq7AlDgaQyOSm5dvWb9BF07ePU2WLQn9AGqOIdQ20xhaqXxhmZvDHvUL559+VPGg3gF0qh0p5ORhKDmEZnQuR0GXQVME0PM7vp', 'sender': 'mOesTKP314sKfdzRqiNUOliCW1Eb5s3us6s7aKoNAko=', 'salt': 'NB/U5yGBbEjsh+B9dmnPMyVzT+gsHeULJuoIv5WpXFE=', 'nonce': 'BBOpkQDUp1RT32Z5', 'bundle': '3ee365322f63c26aa5f39f495db3ff99', 'sha256': 'c943dd68a7d0612fdf96384e54933b911edcdd2d81989ec5836d36d74432af2c'}

def digest(data):
    return hashlib.sha256(data).hexdigest()

def require(ok):
    if not ok:
        raise ValueError("verification failed")

def excerpt(plan):
    raw = plan["source"]
    require(digest((raw.strip("\n") + "\n").encode()) == SOURCE)
    lines = [s for s in raw.splitlines() if digest(s.encode()) == LINE]
    require(len(lines) == 1)
    piece = lines[0][54:83]
    require(digest(piece.encode()) == EXCERPT and raw.count(piece) == 1)
    units = [u for u in plan["units"] if piece in u["source"]]
    require(len(units) == 1)
    u = units[0]
    require(u["id"] == "MS-022:p0037:u000" and u["mode"] == "explain"
            and u["spoken"].count(piece) == 1 and not u["review"]
            and not u.get("review_flags") and u["reading_mode_verified"]
            and not u.get("critical_terms"))
    offset = u["source"].index(piece)
    pos = u["start_cp"] + offset
    char = u["start_utf16"] + len(u["source"][:offset].encode("utf-16le")) // 2
    require(raw[pos:pos+len(piece)] == piece)
    return dict(u, source=piece, spoken=piece, source_sha256=EXCERPT, spoken_sha256=EXCERPT,
                start_cp=pos, end_cp=pos+len(piece), start_utf16=char,
                end_utf16=char+len(piece.encode("utf-16le"))//2)

def recipient(runtime, source_key):
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import rsa
    crypto = runtime.crypto
    public = runtime.read_json(runtime.HERE / "receiver-public.json")
    header = dict(version=crypto.INGRESS_VERSION, receiver=public,
                  namespace=crypto.namespace_for(LESSON), lesson_id=LESSON,
                  sender_public_b64=BINDING["sender"], salt_b64=BINDING["salt"],
                  nonce_b64=BINDING["nonce"], bundle_id=BINDING["bundle"])
    cipher = base64.b64decode(BINDING["cipher"], validate=True)
    der = crypto.open_input(source_key, public, runtime.read_json(runtime.HERE / "receiver-wrapped.json"),
                            dict(header=header, cipher_sha256=digest(cipher)), cipher, LESSON)
    require(digest(der) == BINDING["sha256"])
    pub = serialization.load_der_public_key(der)
    require(isinstance(pub,rsa.RSAPublicKey) and pub.key_size == 3072)
    return pub

def package(pub, audio, receipt, run_id):
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.asymmetric import padding
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    with wave.open(io.BytesIO(audio), "rb") as w:
        require(w.getnchannels()==1 and w.getsampwidth()==2 and w.getframerate()==24000
                and 0.5 < w.getnframes()/24000 < 18)
    buf=io.BytesIO()
    with zipfile.ZipFile(buf,"w") as z:
        z.writestr("candidate.wav",audio)
        z.writestr("receipt.json",json.dumps(dict(run=run_id, piece=EXCERPT, audio=digest(audio),
                   settings=receipt["render_settings_sha256"], source=SOURCE),sort_keys=True))
    key=AESGCM.generate_key(bit_length=256)
    nonce=os.urandom(12)
    wrap=pub.encrypt(key,padding.OAEP(mgf=padding.MGF1(hashes.SHA256()),algorithm=hashes.SHA256(),label=CONTEXT))
    return wrap+nonce+AESGCM(key).encrypt(nonce,buf.getvalue(),CONTEXT)

def main(model, dest):
    sys.path.insert(0,str(ROOT/"engine"/"bora-production"))
    import runtime
    import fp32_renderer
    from single_pass_renderer import SinglePassRenderer
    require(os.environ["GITHUB_REPOSITORY"]=="quddnr0107-lgtm/korean-voice"
            and os.environ["GITHUB_EVENT_NAME"]=="push"
            and os.environ["GITHUB_REF"]=="refs/heads/"+BRANCH
            and os.environ["GITHUB_WORKFLOW_REF"].endswith("/"+WORKFLOW+"@refs/heads/"+BRANCH)
            and os.environ["GITHUB_RUN_ATTEMPT"]=="1" and not dest.exists())
    secret=base64.b64decode(os.environ.pop("ADMIN_LAW_PREMIUM_SOURCE_KEY_B64"), validate=True)
    fp32_renderer.require_guard()
    require(len(secret)==32)
    campaign=runtime.read_json(runtime.HERE/"campaign.json")
    items=[r for r in campaign["inputs"] if r["id"]==LESSON]
    require(len(items)==1 and items[0]["cipher_sha256"]==INPUT_CIPHER)
    pub=recipient(runtime,secret)
    plan,_=runtime.course_plan(LESSON,campaign,secret,"single_pass")
    unit=excerpt(plan)
    del plan,_,secret
    renderer=SinglePassRenderer(model)
    settings=renderer.render_settings
    require(settings["model_revision"]=="0c0e3051f131929182e2c023b9537f8b1c68adfe"
            and settings["speaker"]=="Sohee" and settings["dtype"]=="float32"
            and settings["model"]=="Qwen/Qwen3-TTS-12Hz-1.7B-CustomVoice")
    with tempfile.TemporaryDirectory(dir=os.environ["RUNNER_TEMP"]) as tmp:
        folder=Path(tmp)/"unit"
        receipt=renderer.render_unit(unit,folder)
        require(receipt["status"]=="passed" and receipt["natural_eos"]
                and receipt["source_sha256"]==EXCERPT and receipt["spoken_sha256"]==EXCERPT)
        data=package(pub,(folder/"final.wav").read_bytes(),receipt,os.environ["GITHUB_RUN_ID"])
    with dest.open("xb") as f:
        f.write(data)

if __name__=="__main__":
    # Suppress Python, native and child diagnostics before importing the private-processing stack.
    status=1
    with open(os.devnull,"wb") as null:
        os.dup2(null.fileno(),1); os.dup2(null.fileno(),2)
    try:
        main(Path(sys.argv[1]),Path(sys.argv[2]))
        status=0
    except BaseException:
        pass
    sys.exit(status)
