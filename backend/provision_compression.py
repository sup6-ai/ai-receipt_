"""Provision the pinned upstream Caveman binary once on the server."""
import hashlib, os, platform, shutil, tempfile, urllib.request
from pathlib import Path

ROOT=Path(os.environ.get('COMPRESSION_DIR','/compression'))
BASE='https://github.com/JuliusBrussee/caveman/releases/download/bin-v5.0.0/'
DIGESTS={'amd64':'f994e12024f83c8be1646748f8f5e545eb38c710c3b7b282f6bc9bc787c0f94b','arm64':'accaa7c73fc20ba66af4035526452a142c8af234fb6ecf1110901300b31b38bb'}
NOTICES={'LICENSE':'cfc7749b96f63bd31c3c42b5c471bf756814053e847c10f3eb003417bc523d30','NOTICE':'14a6f7ba4406a876c904dd2a167cd4f05d348cb3e53af2a3c5164b724ba7c129','THIRD_PARTY_GO_LICENSES.tar.gz':'b87bf3736b79cdbe001c5aba83227a6320f18e3a3906329e0e1dd981402a2026'}

def download(name,target,digest):
    if target.is_file() and hashlib.sha256(target.read_bytes()).hexdigest()==digest: return
    target.parent.mkdir(parents=True,exist_ok=True)
    fd,tmp=tempfile.mkstemp(dir=target.parent);os.close(fd)
    try:
        with urllib.request.urlopen(BASE+name,timeout=120) as r, open(tmp,'wb') as f: shutil.copyfileobj(r,f)
        if hashlib.sha256(Path(tmp).read_bytes()).hexdigest()!=digest: raise RuntimeError('Caveman checksum mismatch')
        os.replace(tmp,target)
    finally: Path(tmp).unlink(missing_ok=True)

def main():
    ROOT.mkdir(parents=True,exist_ok=True)
    arch={'x86_64':'amd64','aarch64':'arm64'}.get(platform.machine())
    if not arch: raise RuntimeError('Unsupported server architecture')
    download('caveman-engine_linux_'+arch,ROOT/'caveman-engine',DIGESTS[arch]);(ROOT/'caveman-engine').chmod(0o755)
    for name,digest in NOTICES.items(): download(name,ROOT/'licenses'/name,digest)
    print('Caveman engine provisioned.')
if __name__=='__main__':main()
