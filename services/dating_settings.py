from datetime import date
from services.dating_policy import adult

FIELDS = ('display_name','birth_date','gender','interested_in','body_type','ethnicity','smoking','drinking','interests','children','wants_children','religion','occupation','location','relationship_goal','bio','photo_visibility','photo_key','active')
VISIBILITY = ('everyone','members','coins','followers','matches','private')

def normalize(form, photo_keys):
    def value(key, limit=120):
        v = form.get(key, '').strip()
        if len(v)>limit:
            raise ValueError(f'{key.replace("_"," ")} is too long.')
        return v
    data = {k:value(k, 2000 if k=='bio' else 80 if k=='display_name' else 120) for k in FIELDS if k not in ('birth_date','interested_in','interests','children','active')}
    try:
        data['birth_date'] = date.fromisoformat(form.get('birth_date',''))
    except ValueError:
        raise ValueError('Enter a valid birth date.')
    if not adult(data['birth_date']):
        raise ValueError('Dating is available to adults aged 18 and older.')
    for k in ('interested_in','interests'):
        data[k] = list(dict.fromkeys(v.strip().casefold() for v in value(k,500).split(',') if v.strip()))
        if not data[k] or len(data[k])>20:
            raise ValueError('Enter between 1 and 20 preferences or interests.')
    raw = value('children')
    try:
        data['children'] = int(raw) if raw else None
    except ValueError:
        raise ValueError('Enter a valid number of children.')
    if data['children'] is not None and not 0<=data['children']<=100:
        raise ValueError('Invalid number of children.')
    data['gender'] = data['gender'].casefold()
    for k in ('display_name','gender','location','relationship_goal','bio'):
        if not data[k]:
            raise ValueError(f'{k.replace("_"," ")} is required.')
    if data['photo_visibility'] not in VISIBILITY:
        raise ValueError('Invalid photo visibility.')
    data['active'] = form.get('active')=='1'
    if data['photo_key'] and data['photo_key'] not in photo_keys:
        raise ValueError('Choose an approved photo belonging to you.')
    if data['active'] and not data['photo_key']:
        raise ValueError('Choose an approved photo before activating dating.')
    data['photo_key'] = data['photo_key'] or None
    return data

def load(conn, uid):
    row = conn.execute('SELECT '+','.join(FIELDS)+' FROM dating_profiles WHERE user_id=%s',(uid,)).fetchone()
    if not row: return {}
    profile = dict(zip(FIELDS,row))
    dob = registered_birth_date(conn, uid)
    if not adult(dob) or profile['birth_date'] != dob:
        profile['active'] = False
    return profile

def registered_birth_date(conn, uid):
    row = conn.execute('SELECT date_of_birth FROM registration_account WHERE user_id=%s',(uid,)).fetchone()
    return row[0] if row else None

def save(conn, uid, data):
    conn.execute('INSERT INTO dating_profiles (user_id,'+','.join(FIELDS)+') VALUES ('+','.join(['%s']*(len(FIELDS)+1))+') ON CONFLICT (user_id) DO UPDATE SET '+','.join(k+'=EXCLUDED.'+k for k in FIELDS)+',updated_at=NOW()', (uid,*(data[k] for k in FIELDS)))
