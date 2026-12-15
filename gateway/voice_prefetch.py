"""Fetch OmniVoice's own bundled tokenizer, not the separately licensed fallback."""
import os

def prepare(snapshot_download):
    from services.omnivoice_checkpoint import resolve_omnivoice_checkpoint, omnivoice_pin_kwargs
    repo = resolve_omnivoice_checkpoint()
    if repo != 'k2-fsa/OmniVoice':
        raise ValueError('Unexpected OmniVoice model; refusing to change it')
    revision = omnivoice_pin_kwargs(repo).get('revision')
    if not revision or len(revision) != 40:
        raise ValueError('A verified model revision is required')
    path = snapshot_download(repo_id=repo, revision=revision, allow_patterns=['audio_tokenizer/*'])
    root = os.path.join(path, 'audio_tokenizer')
    for name in ('config.json', 'model.safetensors', 'preprocessor_config.json', 'LICENSE'):
        if not os.path.isfile(os.path.join(root, name)):
            raise ValueError('Bundled tokenizer is incomplete')
    return path

if __name__ == '__main__':
    import sys
    sys.path.insert(0, '/app/backend')
    from huggingface_hub import snapshot_download
    prepare(snapshot_download)
