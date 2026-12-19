"""Revert the VoiceStudio group's image and gpu_classes to the known-good
stable configuration, and restore .env's VOICE_IMAGE_DIGEST to match.

Run this right after any experimental-image benchmark (e.g. benchmark_fp16.py)
to close the loop: the group's image patch and .env edit made to run the
experiment do not revert themselves, and start_voice.py's own validate()
intentionally refuses to run anything but this exact configuration.
"""
import pathlib, subprocess, sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
STABLE_DIGEST = 'sha256:815f8f9ab8acabffb0034d880620f96c2f8ae78182b16a80ab662b83ac243b3c'


def main():
    subprocess.run([sys.executable, str(ROOT / 'scripts' / 'configure_image.py'),
                     '--authorized', '--digest', STABLE_DIGEST], check=True)
    subprocess.run([sys.executable, str(ROOT / 'scripts' / 'configure_gpu_classes.py'),
                     '--authorized', '--mode', 'auto'], check=True)

    env_path = ROOT / '.env'
    lines = env_path.read_text(encoding='utf-8').splitlines()
    out = []
    found = False
    for line in lines:
        if line.startswith('VOICE_IMAGE_DIGEST='):
            out.append('VOICE_IMAGE_DIGEST=' + STABLE_DIGEST)
            found = True
        else:
            out.append(line)
    if not found:
        raise SystemExit('VOICE_IMAGE_DIGEST not found in .env')
    env_path.write_text('\n'.join(out) + '\n', encoding='utf-8')
    print('Image, gpu_classes (auto) et VOICE_IMAGE_DIGEST restaurés à la version stable.')


if __name__ == '__main__':
    main()
