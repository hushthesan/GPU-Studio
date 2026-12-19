"""Set the VoiceStudio group's container image (digest-pinned), for A/B
testing an experimental image against the stable one without rebuilding or
touching anything else.

Only touches container.image on an already-stopped group. Does not start
the GPU, does not touch gpu_classes, priority, replicas, autostart or
networking. Always pass the full "ghcr.io/<owner>/gpu-studio@sha256:..."
reference so there is no ambiguity about which exact, already-published
digest is being switched to.
"""
import argparse, json, pathlib, urllib.request

ROOT = pathlib.Path(__file__).resolve().parent.parent
GROUP = 'gpu-voice-manual'
IMAGE_PREFIX = 'ghcr.io/hushthesan/gpu-studio@'


def request(url, headers, method='GET', body=None):
    data = json.dumps(body).encode() if body is not None else None
    h = {'User-Agent': 'Mozilla/5.0', **headers}
    if data is not None:
        h['Content-Type'] = 'application/merge-patch+json'
    q = urllib.request.Request(url, data=data, headers=h, method=method)
    with urllib.request.urlopen(q, timeout=15) as response:
        raw = response.read()
        return json.loads(raw) if raw else {}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--authorized', action='store_true')
    parser.add_argument('--digest', required=True, help='sha256:<64 hex chars>, no tag, no prefix')
    args = parser.parse_args()
    if not args.authorized:
        raise SystemExit('Explicit authorisation required')
    if not args.digest.startswith('sha256:') or len(args.digest) != 71:
        raise SystemExit('--digest must be sha256:<64 hex chars>')

    env = dict(line.split('=', 1) for line in (ROOT / '.env').read_text(encoding='utf-8').splitlines() if '=' in line and not line.startswith('#'))
    sh = {'Salad-Api-Key': env['SALAD_API_KEY']}
    url = 'https://api.salad.com/api/public/organizations/midas-voice/projects/default/containers/' + GROUP

    group = request(url, sh)
    state = group.get('current_state', {})
    counts = state.get('instance_status_counts', {})
    if state.get('status') != 'stopped' or any(counts.get(k) != 0 for k in ('allocating_count', 'creating_count', 'running_count', 'stopping_count')):
        raise SystemExit('Group must be fully stopped before changing the image')
    if group.get('pending_change') is not False:
        raise SystemExit('Group has a pending change; wait for it to settle')

    new_image = IMAGE_PREFIX + args.digest
    current = group.get('container', {}).get('image')
    if current == new_image:
        print('Image already set to', new_image)
        return

    patch_body = {'container': {'image': new_image}}
    request(url, sh, 'PATCH', patch_body)

    confirm = request(url, sh)
    confirmed = confirm.get('container', {}).get('image')
    if confirmed != new_image:
        raise SystemExit('Image update did not take effect as expected: ' + str(confirmed))
    print('Image set to', new_image)


if __name__ == '__main__':
    main()
