"""Save an authenticated VideoStudio snapshot locally, with no secret in arguments."""
import argparse, base64, datetime, hashlib, json, os, pathlib, tarfile, tempfile, time, urllib.parse, urllib.request

ROOT = pathlib.Path(__file__).resolve().parent.parent

def collect(url, password, destination):
    parsed = urllib.parse.urlsplit(url)
    if parsed.scheme != 'https' or not parsed.hostname or not parsed.hostname.endswith('.salad.cloud') or parsed.username or parsed.password or parsed.query or parsed.fragment or parsed.path not in ('','/'):
        raise ValueError('Expected an HTTPS Salad gateway origin')
    if len(password) < 32: raise ValueError('Missing gateway password')
    origin = 'https://' + parsed.netloc
    authorization = 'Basic ' + base64.b64encode(('studio:' + password).encode()).decode()
    req = urllib.request.Request(origin + '/_studio/snapshot', method='POST', headers={'Authorization':authorization, 'Origin':origin, 'User-Agent':'Mozilla/5.0'})
    class NoRedirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, req, fp, code, msg, headers, newurl): return None
    destination.mkdir(parents=True, exist_ok=True)
    fd, temp = tempfile.mkstemp(dir=destination, prefix='.partial-')
    try:
        with os.fdopen(fd, 'wb') as out, urllib.request.build_opener(NoRedirect()).open(req, timeout=180) as response:
            while True:
                chunk = response.read(65536)
                if not chunk: break
                out.write(chunk)
            out.flush(); os.fsync(out.fileno())
        with tarfile.open(temp, 'r:gz') as archive:
            for member in archive:
                name = pathlib.PurePosixPath(member.name)
                if name.is_absolute() or '..' in name.parts or not member.isfile(): raise ValueError('Unsafe snapshot member')
                f = archive.extractfile(member)
                while f.read(65536): pass
        digest = hashlib.file_digest(open(temp, 'rb'), 'sha256').hexdigest()
        target = destination / ('videostudio-' + datetime.datetime.now(datetime.timezone.utc).strftime('%Y%m%dT%H%M%S%fZ') + '.tar.gz')
        os.replace(temp, target)
        return target, digest
    finally:
        if os.path.exists(temp): os.unlink(temp)

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--watch', action='store_true')
    parser.add_argument('--interval', type=int, default=60)
    args = parser.parse_args()
    if args.interval < 30: raise SystemExit('Minimum interval: 30 seconds')
    env = dict(line.split('=',1) for line in (ROOT/'.env').read_text(encoding='utf-8').splitlines() if '=' in line and not line.startswith('#'))
    base = env.get('VIDEO_GATEWAY_URL', '')
    while True:
        try:
            path, digest = collect(base, env.get('VIDEO_STUDIO_PASSWORD',''), ROOT/'video-data'/'configurations')
            print(json.dumps({'snapshot':str(path), 'sha256':digest}), flush=True)
        except Exception as exc:
            print('Snapshot unavailable:', type(exc).__name__, flush=True)
            if not args.watch: raise
        if not args.watch: return
        time.sleep(args.interval)

if __name__ == '__main__': main()
