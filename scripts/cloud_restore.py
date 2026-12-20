"""Restore one authenticated NamVibe snapshot into a new private volume directory."""
import os
import io
import json
import hashlib
import zipfile
import tempfile
from pathlib import Path
from base64 import urlsafe_b64decode
import psycopg
from cryptography.hazmat.primitives.ciphers.aead import AESGCM


def restore(target, encrypted, key):
    raw = AESGCM(key).decrypt(encrypted[:12], encrypted[12:], b'namvibe-deplexo-v1')
    with zipfile.ZipFile(io.BytesIO(raw)) as archive:
        manifest = json.loads(archive.read('manifest.json'))
        with tempfile.TemporaryDirectory(dir=target.parent) as folder:
            staging = Path(folder) / 'restore'
            for name, digest in manifest.items():
                path = Path(name)
                if '..' in path.parts or path.parts[0] not in ('private', 'call_push'):
                    raise ValueError('Invalid backup path')
                dest = staging / path
                dest.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
                with dest.open('xb') as f:
                    f.write(archive.read(name))
                if hashlib.sha256(dest.read_bytes()).hexdigest() != digest:
                    raise ValueError('Backup integrity failure')
            if not (staging / 'call_push/identity.json').is_file() or target.exists():
                raise ValueError('Refusing incomplete or conflicting restore')
            (staging / '.verified').write_text(str(len(manifest)))
            staging.rename(target)
    return len(manifest)


def bootstrap():
    os.umask(0o077)
    target = Path('/data/namvibe-v1')
    if not target.exists():
        with psycopg.connect(os.environ['DATABASE_URL'], connect_timeout=10) as conn:
            encrypted = conn.execute('SELECT payload FROM namvibe_move_dec20.bundle WHERE id=1').fetchone()[0]
        restore(target, encrypted, urlsafe_b64decode(os.environ['NV_MIGRATION_KEY']))
    print('Volume verification count:', int((target / '.verified').read_text()), flush=True)
    os.environ.pop('NV_MIGRATION_KEY', None)
    os.execvp('gunicorn', ['gunicorn', '-c', 'scripts/gunicorn_config.py', '--bind', '0.0.0.0:8080',
                            '--worker-class', 'gthread', '--workers', '1', '--threads', '4', '--timeout', '120', 'app:app'])


if __name__ == '__main__':
    bootstrap()
