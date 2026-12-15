"""Scheduled guest demos and per-feature counters. No member data in counters."""
from contextlib import closing
from datetime import datetime
from zoneinfo import ZoneInfo
from pathlib import Path
import os
import sqlite3
import time
from flask import abort, session

FEATURES = ('Live','Calls','Dating','Profiles','Wallet','Gifts','Pink Friday','Groups','Games')
ZONE = ZoneInfo('Africa/Windhoek')
PREFIX = 'Demo · '


def schedule(form):
    def parse(key):
        value = form.get(key)
        if not value:
            return None
        try:
            return datetime.strptime(value, '%Y-%m-%dT%H:%M').replace(tzinfo=ZONE)
        except ValueError:
            abort(400)
    start, end = parse('starts'), parse('ends')
    if end and end <= max(start or datetime.now(ZONE), datetime.now(ZONE)):
        abort(400)
    return start, end


def metrics(feature=None, event=None):
    # Local aggregate counters are best effort and never gate registration.
    try:
        base = Path(os.getenv('NAMVIBE_PRIVATE_STORAGE_ROOT') or 'instance/private')
        base.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(base/'guest-tour.sqlite',timeout=.25)) as db, db:
            db.execute('CREATE TABLE IF NOT EXISTS totals (feature TEXT,event TEXT,n INTEGER,PRIMARY KEY(feature,event))')
            if feature in FEATURES and event in ('view','join','registration'):
                db.execute('INSERT INTO totals VALUES (?,?,1) ON CONFLICT(feature,event) DO UPDATE SET n=n+1',(feature,event))
                return
            return {(key,event):n for key,event,n in db.execute('SELECT feature,event,n FROM totals')}
    except (OSError, sqlite3.Error):
        return None


def converted():
    source = session.pop('tour_source',None)
    if source and time.time()-source[1] < 86400:
        metrics(source[0],'registration')
