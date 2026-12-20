"""Photo-first public product discovery using the same moderated catalog and privacy predicates."""
from services import business_hub as hub,business_growth as growth

TILE_FIELDS=f"""c.id,c.title,c.description,c.kind,c.price,c.expires_on,d.id,d.business_name,
 d.region_slug,d.category,d.town,d.accept_requests,u.username,{growth.ACTIVE_PROMOTION},
 ARRAY(SELECT p.id FROM business_catalog_photos p WHERE p.item_id=c.id AND p.state='published' ORDER BY p.id LIMIT 4)"""
KEYS=("id","title","description","kind","price","expires_on","bid","business","region","category","town","accept_requests","username","sponsored","photos")

def tile(row):return dict(zip(KEYS,row))

def filters(args):
    region=args.get("region","");category=args.get("category","");kind=args.get("kind","")
    q=(args.get("q","") or "").strip()[:80]
    try:offset=int(args.get("offset",0))
    except (TypeError,ValueError):raise ValueError("Invalid page.")
    offers=args.get("offers")=="1"
    view=args.get("view","shop")
    if (region and region not in hub.REGIONS) or (category and category not in hub.CATEGORIES) or kind not in ("","product","service","offer") or view not in ("shop","stores") or not 0<=offset<=1200:
        raise ValueError("Invalid shop filter.")
    if offers:kind="offer"
    return dict(region=region,category=category,kind=kind,q=q,offset=offset,offers=offers,view=view)

def product_feed(conn,viewer=None,region="",category="",kind="",q="",offset=0,**unused):
    where,params=hub.public_predicate(viewer)
    if region:where+=" AND d.region_slug=%s";params.append(region)
    if category:where+=" AND d.category=%s";params.append(category)
    if kind:where+=" AND c.kind=%s";params.append(kind)
    if q:
        where+=" AND strpos(lower(concat_ws(' ',c.title,c.description,d.business_name,d.town)),lower(%s))>0";params.append(q)
    rows=conn.execute(f"""SELECT {TILE_FIELDS} FROM business_catalog c
       JOIN business_directory d ON d.id=c.business_id JOIN users u ON u.id=d.user_id
       WHERE {where} AND {growth.LIVE_ITEM}
       ORDER BY (c.kind='offer') DESC,c.updated_at DESC,c.id DESC LIMIT 25 OFFSET %s""",[*params,offset]).fetchall()
    return [tile(r) for r in rows]

def product_detail(conn,iid,viewer=None):
    where,params=hub.public_predicate(viewer)
    row=conn.execute(f"""SELECT {TILE_FIELDS},d.user_id FROM business_catalog c
       JOIN business_directory d ON d.id=c.business_id JOIN users u ON u.id=d.user_id
       WHERE {where} AND {growth.LIVE_ITEM} AND c.id=%s""",[*params,iid]).fetchone()
    if not row:return None
    result=tile(row)
    result["owner"]=row[-1]==viewer
    result["saved"]=bool(viewer and conn.execute("SELECT 1 FROM business_saved_items WHERE user_id=%s AND item_id=%s",(viewer,iid)).fetchone())
    return result
