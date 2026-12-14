"""Bundle public styles only. Keep per-visitor HTML and feeds private."""
import gzip
from hashlib import sha256
from pathlib import Path
from flask import Response, abort, request

def install(bp):
    root = Path(__file__).resolve().parents[1] / 'static'
    assets = {}
    paths = {}
    for member in (False, True):
        names = ['app', 'posts', 'friend-shortcuts' if member else 'guest-editions', 'member-app']
        if member:
            names.append('stories-modern')
        names.append('home-stream')
        if member:
            names.append('activity-panel')
        names.extend(['namvibe-player-live', 'home-keys', 'home-discovery'])
        files = [root / 'css' / (name + '.css') for name in names] + [root / 'cast/slots.css']
        if not all(p.is_file() for p in files):
            continue
        css = b'\n'.join(p.read_bytes() for p in files)
        key = sha256(css).hexdigest()[:20]
        assets[key] = (css, gzip.compress(css, compresslevel=7, mtime=0))
        paths[member] = '/static/css/nvpack-' + key + '.css?v=' + key

    @bp.app_context_processor
    def home_assets():
        return {'nv_home_styles': paths}

    @bp.get('/static/css/nvpack-<key>.css')
    def home_css(key):
        if key not in assets:
            abort(404)
        compressed = request.accept_encodings['gzip'] > 0
        response = Response(assets[key][int(compressed)], mimetype='text/css')
        if compressed:
            response.headers['Content-Encoding'] = 'gzip'
        response.vary.add('Accept-Encoding')
        response.headers['Cache-Control'] = 'public, max-age=31536000, immutable'
        response.set_etag(key + ('-gz' if compressed else '-plain'))
        return response.make_conditional(request)
