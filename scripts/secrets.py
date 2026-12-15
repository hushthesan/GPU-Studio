"""Secure-ish local console entry: input is masked, credentials never passed as arguments."""
import getpass, os, pathlib, subprocess, sys
p=pathlib.Path(__file__).resolve().parent.parent / '.env'
if p.exists(): sys.exit('.env already exists; refusing to overwrite')
fd=os.open(str(p), os.O_WRONLY|os.O_CREAT|os.O_EXCL, 0o600)
os.close(fd)
try:
    if os.name == 'nt':
        user=subprocess.check_output(['whoami'],text=True).strip()
        subprocess.run(['icacls',str(p),'/inheritance:r','/grant:r',user+':(F)'],check=True,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
    values={}
    for name in ['SALAD_API_KEY','GUARD_TOKEN']:
        v=getpass.getpass(name+': ')
        if not v or any(c in v for c in '\r\n'): raise ValueError('Invalid value')
        values[name]=v
    with p.open('w',encoding='utf-8',newline='\n') as f:
        for k,v in values.items(): f.write(k+'='+v+'\n')
    print('Local credentials saved with restricted permissions.')
except BaseException:
    p.unlink(missing_ok=True)
    raise
