"""Set the VoiceStudio group's Salad gpu_classes list (native multi-GPU fallback).

Only touches resources.gpu_classes on an already-stopped group. Does not
start the GPU, does not touch the image, priority, replicas, autostart or
networking. Salad itself then assigns "the first available GPU class" to
each new instance (its own documented fallback behaviour) -- we never
reassign or interrupt a progressing download ourselves.
"""
import argparse, json, pathlib, urllib.error, urllib.request

ROOT = pathlib.Path(__file__).resolve().parent.parent
GROUP = 'gpu-voice-manual'

GPU_CLASSES = {
    '3090': 'a5db5c50-cbcb-4596-ae80-6a0c8090d80f',    # RTX 3090 24GB - cheapest, tried first
    '3090ti': '9998fe42-04a5-4807-b3a5-849943f16c38',  # RTX 3090 Ti 24GB - 2nd choice
    '4090': 'ed563892-aacd-40f5-80b7-90c9be6c759b',    # RTX 4090 24GB - 3rd choice
}
AUTO_ORDER = ['3090', '3090ti', '4090']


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
    parser.add_argument('--mode', choices=['auto', 'manual'], default='auto')
    parser.add_argument('--gpu', choices=list(GPU_CLASSES), help='required with --mode manual')
    args = parser.parse_args()
    if not args.authorized:
        raise SystemExit('Explicit authorisation required')
    if args.mode == 'manual' and not args.gpu:
        raise SystemExit('--gpu is required with --mode manual')

    env = dict(line.split('=', 1) for line in (ROOT / '.env').read_text(encoding='utf-8').splitlines() if '=' in line and not line.startswith('#'))
    sh = {'Salad-Api-Key': env['SALAD_API_KEY']}
    url = 'https://api.salad.com/api/public/organizations/midas-voice/projects/default/containers/' + GROUP

    group = request(url, sh)
    state = group.get('current_state', {})
    counts = state.get('instance_status_counts', {})
    if state.get('status') != 'stopped' or any(counts.get(k) != 0 for k in ('allocating_count', 'creating_count', 'running_count', 'stopping_count')):
        raise SystemExit('Group must be fully stopped before changing gpu_classes')
    if group.get('pending_change') is not False:
        raise SystemExit('Group has a pending change; wait for it to settle')

    if args.mode == 'auto':
        new_classes = [GPU_CLASSES[k] for k in AUTO_ORDER]
    else:
        new_classes = [GPU_CLASSES[args.gpu]]

    current = group.get('container', {}).get('resources', {}).get('gpu_classes')
    if current == new_classes:
        print('gpu_classes already set to', args.mode, new_classes)
        return

    patch_body = {'container': {'resources': {'gpu_classes': new_classes}}}
    request(url, sh, 'PATCH', patch_body)

    confirm = request(url, sh)
    confirmed = confirm.get('container', {}).get('resources', {}).get('gpu_classes')
    if confirmed != new_classes:
        raise SystemExit('gpu_classes update did not take effect as expected: ' + str(confirmed))
    print('gpu_classes set to', args.mode, new_classes)


if __name__ == '__main__':
    main()
