"""Dating gift catalogue. Paid settlement remains disabled until payout controls exist."""
GIFTS = (
    ('rose','Classic Rose','🌹',0),
    ('letter','Love Letter','💌',0),
    ('tulips','Tulip Bouquet','🌷',50),
    ('gold_rose','Golden Rose','🌹',150),
    ('teddy','Love Teddy','🧸',300),
    ('bouquet','Royal Bouquet','💐',500),
    ('diamond','Diamond Heart','💎',1000),
    ('ring','Forever Ring','💍',2500),
    ('crown','Royal Love Crown','👑',5000),
    ('palace','Love Palace','🏰',10000),
)

def settle_gift(conn, token, sender, recipient, key, message, *, paid_enabled=False):
    """Caller must authorize both members and own the transaction."""
    from services.wallet_service import debit_wallet
    catalog = {g[0]: g for g in GIFTS}
    if sender == recipient or key not in catalog or len(message)>240:
        raise ValueError("Invalid gift")
    price = catalog[key][3]
    if price and not paid_enabled:
        raise ValueError("Premium purchases are not enabled")
    row = conn.execute(
        "INSERT INTO dating_gift_ledger(id,sender_id,recipient_id,gift_key,message,coin_price) VALUES(%s,%s,%s,%s,%s,%s) ON CONFLICT(id) DO NOTHING RETURNING id",
        (token,sender,recipient,key,message,price)).fetchone()
    if not row:
        return False
    if price:
        debit_wallet(conn,sender,price,"Dating gift: "+catalog[key][1],"dating_gift",str(token))
    return True

def current_catalog(conn):
    prices=dict(conn.execute('SELECT gift_key,coin_price FROM dating_gift_prices').fetchall())
    return tuple((key,name,icon,prices.get(key,price) if price else 0) for key,name,icon,price in GIFTS)
