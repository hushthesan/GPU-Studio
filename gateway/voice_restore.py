"""Restore a VoiceStudio snapshot only into a fresh, stopped data directory."""
import os
import pathlib
import shutil
import sqlite3
import tarfile
import tempfile

MAX_BYTES = 100 * 1024 * 1024
MAX_FILES = 10000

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
        databases = list(stage.rglob('omnivoice.db'))
        if len(databases) != 1:
            raise ValueError('Snapshot must contain one VoiceStudio database')
        db = sqlite3.connect(databases[0])
        try:
            if db.execute('PRAGMA integrity_check').fetchone() != ('ok',):
                raise ValueError('Snapshot database failed integrity check')
        finally:
            db.close()
        # The data directory can be a Docker VOLUME mount, so renaming it is unsafe.
        # Copy only after validation and before the backend starts; on failure no
        # ready marker is written and the partial directory remains fail-closed.
        dest.mkdir(exist_ok=True)
        shutil.copytree(stage, dest, dirs_exist_ok=True)
