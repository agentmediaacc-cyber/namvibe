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
        files = [root / 'css' / (name + '.css') for name in names]
        files.extend([root/'css/social-circle.css', root/'css/pulse.css', root/'css/pink.css'])
        if not member:
            files.append(root/'css/guest-welcome.css')
        files.extend([root/'css/portrait-media.css',root/'css/photo-experience.css'])
        if not all(p.is_file() for p in files):
            continue
        css = b'\n'.join(p.read_bytes() for p in files)
        key = sha256(css).hexdigest()[:20]
        assets[key] = (css, gzip.compress(css, compresslevel=7, mtime=0))
        paths[member] = '/static/css/nvpack-' + key + '.css?v=' + key

    modules = ['js/app', 'js/namvibe-player', 'js/home-social', 'js/member-media-controls',
               'js/home-discovery', 'js/guest-feed-async', 'js/pink', 'js/photo-experience']
    bundle = b'\n;\n'.join((root/(name+'.js')).read_bytes() for name in modules)
    script_key = sha256(bundle).hexdigest()[:20]
    scripts = (bundle, gzip.compress(bundle, compresslevel=7,mtime=0))
    script_path = '/static/js/nvpack-' + script_key + '.js?v=' + script_key

    @bp.get('/static/js/nvpack-<key>.js')
    def guest_scripts(key):
        if key != script_key:
            abort(404)
        return deliver(scripts,key,'application/javascript')

    @bp.app_context_processor
    def home_assets():
        return {'nv_home_styles': paths, 'nv_guest_scripts':script_path}

    @bp.get('/static/css/nvpack-<key>.css')
    def home_css(key):
        if key not in assets:
            abort(404)
        return deliver(assets[key],key,'text/css')

    def deliver(variants,key,mime):
        compressed = request.accept_encodings['gzip'] > 0
        response = Response(variants[int(compressed)], mimetype=mime)
        if compressed:
            response.headers['Content-Encoding'] = 'gzip'
        response.vary.add('Accept-Encoding')
        response.headers['Cache-Control'] = 'public, max-age=31536000, immutable'
        response.set_etag(key + ('-gz' if compressed else '-plain'))
        return response.make_conditional(request)
