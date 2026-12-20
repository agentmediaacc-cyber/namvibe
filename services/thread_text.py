"""One PostgreSQL statement per existing-thread text send, including retries."""
from uuid import UUID

# Keep these predicates aligned with resolve_user_state and _user_can_message.
# Never trust an earlier socket join: blocks and restrictions can change.
from services.authz_service import basic_sql

_ALLOWED = f"""
WITH allowed AS (
 SELECT c.id AS cid, s.id AS sid, s.username AS uname, r.id AS rid,
        target.id AS reply
 FROM conversations c
 JOIN users s ON s.id=%(uid)s
 JOIN users r ON r.username=%(recipient)s
 JOIN conversation_participants cp ON cp.conversation_id=c.id AND cp.user_id=s.id
 LEFT JOIN profile_privacy pp ON pp.user_id=r.id
 LEFT JOIN messages target ON target.conversation_id=c.id AND target.id=%(reply)s
    AND target.deleted_at IS NULL AND target.deleted_for_everyone_at IS NULL AND NOT target.is_draft
 WHERE c.id=%(cid)s AND c.user_id_1=least(s.id,r.id)
   AND c.user_id_2=greatest(s.id,r.id) AND s.id<>r.id
   AND (%(reply)s::bigint IS NULL OR target.id IS NOT NULL)
   AND s.account_status NOT IN ('blocked','suspended','rejected','deactivated','inactive','deleted')
   AND r.account_status NOT IN ('blocked','suspended','rejected','deactivated','inactive','deleted')
   AND (NOT EXISTS (SELECT FROM registration_account WHERE user_id=s.id)
        OR ({basic_sql('s')} AND EXISTS (SELECT FROM friends WHERE user_one=c.user_id_1 AND user_two=c.user_id_2))
        OR (s.account_status='verified'
            AND (SELECT count(*) FROM registration_consent WHERE user_id=s.id
                 AND policy_key IN ('terms','privacy','safety','verification_disclosure'))>=4))
   AND (NOT EXISTS (SELECT FROM registration_account WHERE user_id=r.id)
        OR ({basic_sql('r')} AND EXISTS (SELECT FROM friends WHERE user_one=c.user_id_1 AND user_two=c.user_id_2))
        OR (r.account_status='verified'
            AND (SELECT count(*) FROM registration_consent WHERE user_id=r.id
                 AND policy_key IN ('terms','privacy','safety','verification_disclosure'))>=4))
   AND NOT EXISTS (SELECT FROM profile_moderation WHERE user_id IN (s.id,r.id)
                   AND NOT coalesce(account_status IN ('active','under_review'),false))
   AND NOT EXISTS (SELECT FROM profile_blocked WHERE (blocker_id=s.id AND blocked_id=r.id)
                   OR (blocker_id=r.id AND blocked_id=s.id))
   AND CASE pp.allow_messages WHEN 'nobody' THEN false WHEN 'everyone' THEN true
       ELSE EXISTS (SELECT FROM friends WHERE user_one=c.user_id_1 AND user_two=c.user_id_2)
         OR EXISTS (SELECT FROM matches WHERE (user_id_1=s.id AND user_id_2=r.id)
                    OR (user_id_1=r.id AND user_id_2=s.id)) END
)
"""

_SQL = _ALLOWED + """
, inserted AS (
 INSERT INTO messages(conversation_id,sender_id,recipient_id,content,is_read,message_type,
    attachment_url,attachment_name,attachment_mime,attachment_size,reply_to_id,
    is_draft,delivery_status,client_request_id)
 SELECT cid,sid,rid,%(body)s,false,'text','','','',0,reply,false,'sent',%(key)s FROM allowed
 ON CONFLICT(sender_id,client_request_id) DO NOTHING RETURNING *
), bump AS (
 UPDATE conversations c SET last_message_id=i.id,last_message_at=i.created_at,updated_at=now()
 FROM inserted i WHERE c.id=i.conversation_id AND (c.last_message_id IS NULL OR c.last_message_id<i.id)
), notice AS (
 INSERT INTO notifications(user_id,type,title,message,actor_id,reference_type,
    reference_id_value,reference_id_kind,link_url,created_at)
 SELECT i.recipient_id,'message','Message from '||a.uname,
    left(i.content,80)||CASE WHEN length(i.content)>80 THEN '…' ELSE '' END,
    i.sender_id,'message',i.id::text,'bigint','/messages/'||a.uname,now()
 FROM inserted i JOIN allowed a ON a.cid=i.conversation_id
 WHERE NOT EXISTS (SELECT 1 FROM conversation_participants cp
                   WHERE cp.conversation_id=i.conversation_id AND cp.user_id=i.recipient_id
                     AND cp.muted_until>now())
 RETURNING id
)
SELECT i.*,(SELECT id FROM notice) AS notice_id FROM inserted i
UNION ALL
SELECT m.*,NULL FROM messages m JOIN allowed a ON m.conversation_id=a.cid
 AND m.sender_id=a.sid AND m.recipient_id=a.rid AND m.reply_to_id IS NOT DISTINCT FROM a.reply
WHERE m.client_request_id=%(key)s AND m.content=%(body)s AND m.message_type='text'
 AND m.deleted_at IS NULL AND m.deleted_for_everyone_at IS NULL AND NOT m.is_draft
 AND NOT EXISTS (SELECT FROM inserted)
"""


def write_text(conn, uid, data):
    try:
        cid = UUID(str(data.get("conversation_id")))
        reply = int(str(data["reply_to_id"])) if data.get("reply_to_id") else None
    except (ValueError, TypeError):
        return None
    body, recipient, key = (data.get(k) for k in ("content", "recipient", "idempotency_key"))
    if not all(isinstance(v, str) and v.strip() and "\x00" not in v for v in (body, recipient, key)):
        return None
    if len(body)>4000 or len(recipient)>128 or len(key)>120 or (reply and not 0<reply<2**63):
        return None
    with conn.cursor() as cur:
        cur.execute(_SQL, dict(uid=uid, cid=cid, recipient=recipient.strip(),
                               body=body.strip(), key=key.strip(), reply=reply))
        row = cur.fetchone()
        return dict(zip([d[0] for d in cur.description], row)) if row else None


_READ = _ALLOWED + """
, seen AS (
 UPDATE messages m SET delivered_at=coalesce(delivered_at,now()), delivery_status='read',
      read_at=now(),is_read=true
 FROM allowed a WHERE m.conversation_id=a.cid AND m.recipient_id=a.sid AND m.sender_id=a.rid
    AND m.id<=a.reply AND m.read_at IS NULL AND NOT m.is_draft
 RETURNING m.id,m.recipient_id
), cleared AS (
 UPDATE notifications n SET is_read=true FROM seen
 WHERE n.user_id=seen.recipient_id AND n.type='message' AND NOT n.is_read
   AND n.reference_id_value=seen.id::text
), receipts AS (
 INSERT INTO message_read_receipts(message_id,user_id,read_at)
 SELECT id,recipient_id,now() FROM seen ON CONFLICT(message_id,user_id) DO NOTHING
)
UPDATE conversation_participants cp SET last_seen_at=now(),updated_at=now(),
 last_read_message_id=greatest(cp.last_read_message_id,a.reply)
FROM allowed a WHERE cp.conversation_id=a.cid AND cp.user_id=a.sid
 AND EXISTS (SELECT FROM messages m WHERE m.id=a.reply AND m.recipient_id=a.sid)
RETURNING a.reply
"""


def read_through(conn, uid, data):
    """Use the same authorization and target checks for a bounded receipt."""
    try:
        cid = UUID(str(data.get("conversation_id")))
        target = int(str(data.get("until_message_id")))
    except (ValueError, TypeError):
        return None
    recipient = data.get("recipient")
    if not isinstance(recipient, str) or not 0 < target < 2**63 or len(recipient)>128:
        return None
    row = conn.execute(_READ, dict(uid=uid, cid=cid, recipient=recipient, reply=target)).fetchone()
    return row[0] if row else None
