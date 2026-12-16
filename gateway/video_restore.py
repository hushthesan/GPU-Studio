"""Restore a VideoStudio snapshot only into a fresh, stopped data directory."""
import pathlib
import shutil
import tarfile
import tempfile

MAX_BYTES = 2 * 1024 * 1024 * 1024
MAX_FILES = 20000

def restore(archive_path, destination):
    dest = pathlib.Path(destination)
    dest.parent.mkdir(parents=True, exist_ok=True)
    if dest.is_symlink() or (dest.exists() and (not dest.is_dir() or any(dest.iterdir()))):
        raise ValueError('Restore destination must be a fresh directory')
    with tempfile.TemporaryDirectory(prefix='.restore-', dir=dest.parent) as tmp:
        stage = pathlib.Path(tmp) / 'data'
        stage.mkdir()
        seen = set()
        total = 0
        with tarfile.open(archive_path, 'r:gz') as archive:
            for member in archive:
                name = pathlib.PurePosixPath(member.name)
                if (not member.isfile() or name.is_absolute() or not name.parts or
                    any(part in ('', '.', '..') or '\\' in part or ':' in part for part in name.parts) or
                    str(name) in seen or len(seen) >= MAX_FILES):
                    raise ValueError('Unsafe snapshot member')
                total += member.size
                if total > MAX_BYTES or member.size < 0:
                    raise ValueError('Snapshot too large')
                seen.add(str(name))
                target = stage.joinpath(*name.parts)
                target.parent.mkdir(parents=True, exist_ok=True)
                with archive.extractfile(member) as source, target.open('xb') as output:
                    shutil.copyfileobj(source, output)
        # Unlike VoiceStudio's single sqlite database, VideoStudio's state is
        # plain files (inputs, outputs, saved workflow JSON) — there is no
        # database to integrity-check, so a non-empty staged tree is enough.
        if not any(stage.rglob('*')):
            raise ValueError('Snapshot is empty')
        dest.mkdir(exist_ok=True)
        shutil.copytree(stage, dest, dirs_exist_ok=True)
