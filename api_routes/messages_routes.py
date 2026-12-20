from __future__ import annotations

import logging
from flask import Blueprint, abort, flash, jsonify, redirect, render_template, request, session, url_for

from app import _db
from extensions import socketio
from api_routes.profile_routes import _json_or_redirect, _rate_check, _require_auth
from services.messaging_service import (
    archive_conversation,
    conversation_search,
    delete_message_for_everyone,
    delete_message_for_me,
    edit_message,
    get_draft,
    get_conversation,
    get_conversation_snapshot,
    get_message,
    get_typing_state,
    list_conversations,
    list_conversations_page,
    list_messages,
    mark_read,
    mute_conversation,
    pin_conversation,
    react_message,
    remove_reaction,
    search_messages,
    send_message,
    save_draft,
    set_typing,
)
from services.profile_service import _normalize_username

logger = logging.getLogger("namvibe.messages")
messages_bp = Blueprint("messages_bp", __name__, url_prefix="/messages")


def _current_user():
    return session.get("user_id")


def _conversation_room(conversation_id: str) -> str:
    return f"messaging:conversation:{conversation_id}"


def _serialize_message(conn, message_id: int):
    msg = get_message(conn, message_id)
    if not msg:
        return None

    return _message_payload(msg)


def _message_payload(msg):
    def _stamp(value):
        if value is None:
            return None
        return value.isoformat() if hasattr(value, "isoformat") else str(value)

    return {
        "id": msg["id"],
        "conversation_id": str(msg["conversation_id"]),
        "sender_id": msg["sender_id"],
        "recipient_id": msg["recipient_id"],
        "content": msg["content"] or "",
        "message_type": msg["message_type"] or "text",
        "attachment_url": msg["attachment_url"] or "",
        "attachment_name": msg["attachment_name"] or "",
        "attachment_mime": msg["attachment_mime"] or "",
        "attachment_size": msg["attachment_size"],
        "reply_to_id": msg["reply_to_id"],
        "edited_at": _stamp(msg.get("edited_at")),
        "read_at": _stamp(msg.get("read_at")),
        "delivered_at": _stamp(msg.get("delivered_at")),
        "delivery_status": msg.get("delivery_status") or "sent",
        "created_at": _stamp(msg.get("created_at")),
        "client_request_id": msg.get("client_request_id"),
        "forwarded_from_id": msg.get("forwarded_from_id"),
        "is_draft": bool(msg.get("is_draft")),
        "deleted_at": _stamp(msg.get("deleted_at")),
        "deleted_for_everyone_at": _stamp(msg.get("deleted_for_everyone_at")),
    }


@messages_bp.route("")
def inbox():
    uid, err = _require_auth()
    if err:
        return err
    q = request.args.get("q", "").strip()
    cursor = request.args.get("cursor")
    archived = request.args.get("archived") == "1"
    unread = not archived and request.args.get("unread") == "1"
    contacts_open = bool(request.args.get("new") or request.args.get("contacts_page"))
    with _db() as conn:
        conversations, next_cursor = list_conversations_page(conn, uid, query=q, limit=30, cursor=cursor, archived=archived, unread=unread)
        contacts, contacts_page, more_contacts = [], 1, False
        if contacts_open or (not conversations and not q and not unread and not archived):
            from services.contact_picker import friend_contacts
            contacts, contacts_page, more_contacts = friend_contacts(conn, uid)
    return render_template("messages/index.html", contact_mode="message", contacts=contacts,
                           contacts_page=contacts_page, more_contacts=more_contacts, user=None,
                           conversations=conversations, query=q, next_cursor=next_cursor, archived=archived,
                           unread=unread, contacts_open=contacts_open)


@messages_bp.route("/<username>")
def thread(username):
    uid, err = _require_auth()
    if err:
        return err
    before = request.args.get("before")
    with _db() as conn:
        conv, other_id, reason = get_conversation(conn, uid, username)
        if reason:
            flash(reason, "error")
            return redirect(url_for("messages_bp.inbox"))
        messages, next_cursor = list_messages(conn, conv["id"], uid, limit=50, before=before)
        with conn.cursor() as cur:
            cur.execute("SELECT id, username, first_name, last_name, avatar, is_online, last_active FROM users WHERE id = %s", (other_id,))
            other_user = dict(zip([d[0] for d in cur.description], cur.fetchone()))
        # get_conversation already enforced the stricter direct message policy.
        # The call creation endpoint rechecks permission at the time of dialing.
        other_user["call_allowed"] = True
        from services.read_group import together
        typing, draft = together(conn, lambda db: get_typing_state(db, conv["id"], uid),
                                 lambda db: get_draft(db, conv["id"], uid))
        mark_read(conn, conv["id"], uid)
    return render_template(
        "messages/thread.html",
        conversation=conv,
        messages=messages,
        other_user=other_user,
        typing=typing,
        user_id=uid,
        next_cursor=next_cursor,
        draft=draft,
    )


def _recipient_id(conn, username):
    with conn.cursor() as cur:
        cur.execute("SELECT id FROM users WHERE username = %s", (_normalize_username(username),))
        row = cur.fetchone()
        return row[0] if row else None


def send_thread_text(uid, data):
    from services.thread_text import write_text
    from services.notification_service import _emit_notification

    with _db() as conn:
        previous = conn.autocommit
        if not getattr(getattr(conn, "info", None), "transaction_status", 0):
            conn.autocommit = True
        try:
            row = write_text(conn, uid, data)
        finally:
            if not conn.closed:
                if not getattr(getattr(conn, "info", None), "transaction_status", 0):
                    conn.autocommit = previous
    if not row:
        return {"ok": False, "error": "Message or conversation unavailable."}
    message = _message_payload(row)
    cid = message["conversation_id"]
    conversation = {"id": cid, "last_message_id": message["id"],
                    "last_message_at": message["created_at"]}

    def publish():
        try:
            room = _conversation_room(cid)
            socketio.emit("messaging:new_message", {"conversation": conversation, "message": message}, to=room)
            socketio.emit("messaging:conversation_updated", {"conversation": conversation}, to=room)
        except Exception:
            logger.warning("Realtime message notification unavailable", exc_info=True)
        _emit_notification(message["recipient_id"], row["notice_id"])

    if row["notice_id"]:
        socketio.start_background_task(publish)
    return {"ok": True, "message_id": message["id"], "conversation_id": cid, "message": message}


@messages_bp.route("/api/send", methods=["POST"])
def api_send():
    uid, err = _require_auth()
    if err:
        return jsonify({"error": "Authentication required"}), 401
    if not _rate_check("messages_send", 20, 60):
        return jsonify({"error": "Rate limit reached."}), 429
    data = request.get_json(silent=True) or request.form
    recipient = (data.get("recipient") or data.get("recipient_username") or "").strip()
    content = (data.get("content") or "").strip()
    message_type = (data.get("message_type") or "text").strip()
    idempotency_key = (data.get("idempotency_key") or "").strip()
    attachment = {
        "url": (data.get("attachment_url") or "").strip(),
        "name": (data.get("attachment_name") or "").strip(),
        "mime_type": (data.get("attachment_mime") or "").strip(),
        "size": data.get("attachment_size") or 0,
    }
    if message_type!="text" or attachment["url"] or attachment["name"] or attachment["mime_type"] or attachment["size"]:
        return jsonify(error="Use the dedicated attachment upload endpoint."),400
    if not content or len(content)>4000:
        return jsonify(error="Enter a message of up to 4000 characters."),400
    if not recipient:
        return jsonify({"error": "Recipient required"}), 400
    if data.get("conversation_id") and idempotency_key and data.get("recipient"):
        result = send_thread_text(uid, data)
        return jsonify(result), 200 if result["ok"] else 400
    with _db() as conn:
        # send_message checks permissions and finds the conversation in this
        # same transaction. Do not repeat the whole thread-opening flow here.
        other_id = _recipient_id(conn, recipient)
        if other_id is None:
            return jsonify({"error": "User not found."}), 400
        result = send_message(
            conn,
            uid,
            other_id,
            content,
            reply_to_id=data.get("reply_to_id"),
            attachment=attachment,
            message_type=message_type,
            idempotency_key=idempotency_key or None,
        )
    if not result.get("ok"):
        return jsonify({"error": result.get("error", "Failed to send message.")}), 400
    with _db() as conn:
        message = _serialize_message(conn, result["message_id"])
        conversation = get_conversation_snapshot(conn, str(result["conversation_id"]), uid)
    if message and conversation:
        room = _conversation_room(str(result["conversation_id"]))
        try:
            socketio.emit("messaging:new_message", {"conversation": conversation, "message": message}, to=room)
            socketio.emit("messaging:conversation_updated", {"conversation": conversation}, to=room)
        except Exception:
            logger.warning("Realtime message notification unavailable", exc_info=True)
    if result.get("conversation_id") is not None:
        result["conversation_id"] = str(result["conversation_id"])
    result["message"] = message
    return jsonify(result)


@messages_bp.route("/api/<conversation_id>/latest")
def api_latest(conversation_id):
    uid, err = _require_auth()
    if err:
        return jsonify({"error": "Authentication required"}), 401
    with _db() as conn:
        # list_messages gates the collection on conversation membership.
        result = list_messages(conn, conversation_id, uid, limit=50, include_details=False)
        if not result:
            return jsonify({"error": "Not found"}), 404
        rows, _ = result
        messages = [_message_payload(row) for row in rows]
        with conn.pipeline():
            deleted = conn.execute(
                "SELECT id FROM messages WHERE conversation_id=%s AND deleted_for_everyone_at IS NOT NULL "
                "ORDER BY deleted_for_everyone_at DESC LIMIT 100", (conversation_id,))
            typing = get_typing_state(conn, conversation_id, uid)
        removed = [r[0] for r in deleted.fetchall()]
    response = jsonify(messages=messages, typing=typing["typing"], removed=removed)
    # Compare the authorized snapshot including edits, receipts, typing and deletions.
    # The client keeps only the validator in memory. Never cache private chat bodies.
    response.add_etag()
    response.headers["Cache-Control"] = "private, no-store"
    return response.make_conditional(request)


@messages_bp.route("/api/<conversation_id>/typing", methods=["POST"])
def api_typing(conversation_id):
    uid, err = _require_auth()
    if err:
        return jsonify({"error": "Authentication required"}), 401
    data = request.get_json(silent=True) or request.form
    is_typing = str(data.get("is_typing", "")).lower() in {"1", "true", "yes", "on"}
    with _db() as conn:
        if not get_conversation_snapshot(conn, conversation_id, uid):
            abort(404)
        set_typing(conn, conversation_id, uid, is_typing)
    return jsonify({"ok": True})


@messages_bp.route("/api/<conversation_id>/read", methods=["POST"])
def api_read(conversation_id):
    uid, err = _require_auth()
    if err:
        return jsonify({"error": "Authentication required"}), 401
    data = request.get_json(silent=True) or request.form
    until_id = data.get("until_message_id")
    with _db() as conn:
        mark_read(conn, conversation_id, uid, until_message_id=until_id)
    return jsonify({"ok": True})


@messages_bp.route("/api/search")
def api_search():
    uid, err = _require_auth()
    if err:
        return jsonify({"error": "Authentication required"}), 401
    q = request.args.get("q", "").strip()
    with _db() as conn:
        results = search_messages(conn, uid, q, limit=20)
        conversations = conversation_search(conn, uid, q, limit=20)
    return jsonify({"messages": results, "conversations": conversations})


@messages_bp.route("/api/message/<message_id>/edit", methods=["POST"])
def api_edit(message_id):
    uid, err = _require_auth()
    if err:
        return jsonify({"error": "Authentication required"}), 401
    data = request.get_json(silent=True) or request.form
    content = data.get("content", "")
    with _db() as conn:
        ok = edit_message(conn, message_id, uid, content)
    return jsonify({"ok": bool(ok)})


@messages_bp.route("/api/message/<message_id>/delete", methods=["POST"])
def api_delete_me(message_id):
    uid, err = _require_auth()
    if err:
        return jsonify({"error": "Authentication required"}), 401
    with _db() as conn:
        ok = delete_message_for_me(conn, message_id, uid)
    return jsonify({"ok": bool(ok)})


@messages_bp.route("/api/message/<message_id>/delete-everyone", methods=["POST"])
def api_delete_everyone(message_id):
    uid, err = _require_auth()
    if err:
        return jsonify({"error": "Authentication required"}), 401
    with _db() as conn:
        ok = delete_message_for_everyone(conn, message_id, uid)
        msg = get_message(conn, message_id) if ok else None
    if msg:
        if msg["message_type"] == "voice":
            _voice_path(message_id).unlink(missing_ok=True)
        elif msg["message_type"] in ("image","file","video"):
            _chat_media_path(message_id).unlink(missing_ok=True)
        try:
            socketio.emit("messaging:removed", {"id":message_id}, to=_conversation_room(str(msg["conversation_id"])))
        except Exception:
            logger.warning("Delete notification unavailable")
    return jsonify({"ok": bool(ok)})


@messages_bp.route("/api/message/<message_id>/react", methods=["POST"])
def api_react(message_id):
    uid, err = _require_auth()
    if err:
        return jsonify({"error": "Authentication required"}), 401
    data = request.get_json(silent=True) or request.form
    emoji = data.get("emoji", "")
    with _db() as conn:
        ok = react_message(conn, message_id, uid, emoji)
    return jsonify({"ok": bool(ok)})


@messages_bp.route("/api/message/<message_id>/reaction", methods=["DELETE"])
def api_remove_reaction(message_id):
    uid, err = _require_auth()
    if err:
        return jsonify({"error": "Authentication required"}), 401
    data = request.get_json(silent=True) or request.form
    emoji = data.get("emoji", "")
    with _db() as conn:
        ok = remove_reaction(conn, message_id, uid, emoji)
    return jsonify({"ok": bool(ok)})


@messages_bp.route("/api/conversation/<conversation_id>/archive", methods=["POST"])
def api_archive(conversation_id):
    uid, err = _require_auth()
    if err:
        return jsonify({"error": "Authentication required"}), 401
    with _db() as conn:
        ok = archive_conversation(conn, conversation_id, uid, request.form.get("enabled","1")=="1")
    return jsonify({"ok": bool(ok)})


@messages_bp.route("/api/conversation/<conversation_id>/pin", methods=["POST"])
def api_pin(conversation_id):
    uid, err = _require_auth()
    if err:
        return jsonify({"error": "Authentication required"}), 401
    with _db() as conn:
        ok = pin_conversation(conn, conversation_id, uid, request.form.get("enabled","1")=="1")
    return jsonify({"ok": bool(ok)})


@messages_bp.route("/api/conversation/<conversation_id>/mute", methods=["POST"])
def api_mute(conversation_id):
    uid, err = _require_auth()
    if err:
        return jsonify({"error": "Authentication required"}), 401
    minutes = request.form.get("minutes", default=60, type=int)
    with _db() as conn:
        ok = mute_conversation(conn, conversation_id, uid, minutes=minutes)
    return jsonify({"ok": bool(ok)})


@messages_bp.route("/api/conversation/<conversation_id>/draft", methods=["POST"])
def api_draft(conversation_id):
    uid, err = _require_auth()
    if err:
        return jsonify({"error": "Authentication required"}), 401
    data = request.get_json(silent=True) or request.form
    attachment = {
        "url": data.get("attachment_url", ""),
        "name": data.get("attachment_name", ""),
        "mime_type": data.get("attachment_mime", ""),
        "size": data.get("attachment_size"),
    }
    with _db() as conn:
        ok = save_draft(conn, conversation_id, uid, draft_text=data.get("draft_text", ""), attachment=attachment)
    return jsonify({"ok": bool(ok)})

def _voice_path(message_id):
    import os
    from pathlib import Path
    root = Path(os.environ.get("NAMVIBE_PRIVATE_STORAGE_ROOT", "instance/private")).resolve()
    return root / "chat-voice" / f"{int(message_id)}.mp3"


@messages_bp.post("/api/voice")
def send_voice_note():
    import os
    import subprocess
    import tempfile
    from uuid import UUID
    uid, err = _require_auth()
    if err:
        return jsonify(error="Sign in to send a voice note."), 401
    if not _rate_check("voice_upload", 12, 60):
        return jsonify(error="Please wait before sending another recording."), 429
    if request.content_length and request.content_length > 9 * 1024 * 1024:
        return jsonify(error="Recording too large."), 413
    try:
        key = str(UUID(request.form.get("idempotency_key", "")))
    except ValueError:
        return jsonify(error="Missing recording identifier."), 400
    recipient = request.form.get("recipient", "")
    with _db() as conn:
        conv, peer, reason = get_conversation(conn, uid, recipient)
        if reason:
            return jsonify(error=reason), 403
    upload = request.files.get("audio")
    raw = upload.stream.read(8 * 1024 * 1024 + 1) if upload else b""
    if not raw or len(raw) > 8 * 1024 * 1024:
        return jsonify(error="Recording is empty or too large."), 400
    fmt = ("matroska" if raw.startswith(bytes.fromhex("1a45dfa3")) else
           "ogg" if raw.startswith(b"OggS") else "mov" if raw[4:8] == b"ftyp" else None)
    if not fmt:
        return jsonify(error="Unsupported recording format."), 415
    import shutil
    ffmpeg = shutil.which("ffmpeg") or "/usr/local/bin/ffmpeg"
    try:
        decoded = subprocess.run([ffmpeg, "-nostdin", "-v", "error", "-protocol_whitelist", "pipe",
            "-f", fmt, "-i", "pipe:0", "-map", "0:a:0", "-vn", "-t", "120", "-ac", "1",
            "-ar", "24000", "-b:a", "48k", "-f", "mp3", "pipe:1"], input=raw,
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, check=True, timeout=15).stdout
    except (subprocess.SubprocessError, OSError):
        return jsonify(error="Could not process this recording."), 422
    if len(decoded) < 300:
        return jsonify(error="Hold the microphone a little longer."), 400
    with _db() as conn, conn.cursor() as cur:
        cur.execute("SELECT pg_advisory_xact_lock(hashtext(%s), %s)", (key, uid))
        cur.execute("SELECT id, recipient_id, message_type FROM messages WHERE sender_id=%s AND client_request_id=%s", (uid, key))
        existing = cur.fetchone()
        if existing:
            if existing[1:] != (peer, "voice"):
                return jsonify(error="Recording identifier in use."), 409
            mid = existing[0]
        else:
            result = send_message(conn, uid, peer, "Voice message", message_type="voice",
                                  idempotency_key=key, attachment={"mime_type":"audio/mpeg","size":len(decoded),"name":"Voice message"})
            if not result["ok"]:
                return jsonify(error=result["error"]), 403
            mid = result["message_id"]
            path = _voice_path(mid)
            path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as tmp:
                tmp.write(decoded)
            os.replace(tmp.name, path)
            cur.execute("UPDATE messages SET attachment_url=%s WHERE id=%s", (url_for("messages_bp.play_voice_note", mid=mid), mid))
        message = _serialize_message(conn, mid)
        snapshot = get_conversation_snapshot(conn, str(conv["id"]), uid)
    try:
        socketio.emit("messaging:new_message", {"message":message,"conversation":snapshot}, to=_conversation_room(str(conv["id"])))
    except Exception:
        logger.warning("Voice notification unavailable")
    return jsonify(ok=True, message=message)


@messages_bp.get("/voice/<int:mid>")
def play_voice_note(mid):
    from flask import send_file
    uid, err = _require_auth()
    if err:
        abort(401)
    with _db() as conn:
        msg = get_message(conn, mid)
        if (not msg or uid not in (msg["sender_id"], msg["recipient_id"]) or msg["message_type"] != "voice"
                or msg.get("deleted_for_everyone_at") or not _voice_path(mid).is_file()):
            abort(404)
    response = send_file(_voice_path(mid), mimetype="audio/mpeg", conditional=True)
    response.cache_control.no_store = True
    return response

def _chat_media_path(mid):
    return _voice_path(mid).parent.parent / "chat-media" / str(int(mid))

@messages_bp.post("/api/media")
def send_chat_media():
    import io, os, tempfile
    from uuid import UUID
    from PIL import Image, ImageOps
    from werkzeug.utils import secure_filename
    uid, err = _require_auth()
    if err:
        return jsonify(error="Authentication required"),401
    if not _rate_check("chat_media", 8, 60):
        return jsonify(error="Please wait before uploading again."),429
    if request.content_length and request.content_length > 9*1024*1024:
        return jsonify(error="File too large"),413
    try:
        key=str(UUID(request.form.get("idempotency_key","")))
    except ValueError:
        return jsonify(error="Invalid upload identifier"),400
    upload=request.files.get("file")
    raw=upload.stream.read(8*1024*1024+1) if upload else b""
    if not raw or len(raw)>8*1024*1024:
        return jsonify(error="Choose a file under 8 MB"),400
    name=secure_filename(upload.filename or "attachment")[:100]
    if raw[4:8]==b"ftyp":
        import subprocess, shutil
        try:
            with tempfile.TemporaryDirectory() as td:
                from pathlib import Path
                src=Path(td)/"input.mp4"; dst=Path(td)/"output.mp4";src.write_bytes(raw)
                subprocess.run([shutil.which("ffmpeg") or "/usr/local/bin/ffmpeg","-nostdin","-v","error","-protocol_whitelist","file,pipe","-f","mov","-i",str(src),"-map","0:v:0","-map","0:a:0?","-t","30","-vf","scale=720:720:force_original_aspect_ratio=decrease:force_divisible_by=2","-c:v","libx264","-threads","1","-preset","fast","-crf","25","-c:a","aac","-movflags","+faststart","-fs","8388608",str(dst)],check=True,timeout=40,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
                raw=dst.read_bytes()
                if not raw or len(raw)>8388608: raise ValueError()
            mime,kind="video/mp4","video"
            name=(name.rsplit(".",1)[0] or "video")+".mp4"
        except (OSError,ValueError,subprocess.SubprocessError):
            return jsonify(error="Could not process video"),422
    elif raw.startswith(b"%PDF-"):
        mime,kind="application/pdf","file"
    else:
        try:
            with Image.open(io.BytesIO(raw)) as im:
                if im.format not in ("JPEG","PNG","WEBP") or im.width*im.height>24000000:
                    raise ValueError()
                im=ImageOps.exif_transpose(im).convert("RGB")
                im.thumbnail((1920,1920))
                buf=io.BytesIO();im.save(buf,format="JPEG",quality=85);raw=buf.getvalue()
            mime,kind="image/jpeg","image"
            name=(name.rsplit(".",1)[0] or "photo")+".jpg"
        except Exception:
            return jsonify(error="Choose a JPEG, PNG, WebP, MP4 or PDF file"),415
    with _db() as conn, conn.cursor() as cur:
        conv,peer,reason=get_conversation(conn,uid,request.form.get("recipient",""))
        if reason:
            return jsonify(error=reason),403
        cur.execute("SELECT pg_advisory_xact_lock(hashtext(%s),%s)",(key,uid))
        cur.execute("SELECT id,recipient_id,message_type FROM messages WHERE sender_id=%s AND client_request_id=%s",(uid,key))
        existing=cur.fetchone()
        if existing:
            if existing[1:]!=(peer,kind):
                return jsonify(error="Upload identifier already used"),409
            mid=existing[0]
        else:
            result=send_message(conn,uid,peer,{"image":"Photo","video":"Video","file":"Document"}[kind],message_type=kind,idempotency_key=key,attachment={"mime_type":mime,"size":len(raw),"name":name})
            if not result.get("ok"):
                return jsonify(error=result.get("error")),403
            mid=result["message_id"]
            path=_chat_media_path(mid);path.parent.mkdir(mode=0o700,parents=True,exist_ok=True)
            with tempfile.NamedTemporaryFile(dir=path.parent,delete=False) as tmp:
                tmp.write(raw)
            os.replace(tmp.name,path)
            cur.execute("UPDATE messages SET attachment_url=%s WHERE id=%s",(url_for("messages_bp.get_chat_media",mid=mid),mid))
        message=_serialize_message(conn,mid)
        snapshot=get_conversation_snapshot(conn,str(conv["id"]),uid)
    try:
        socketio.emit("messaging:new_message",{"message":message,"conversation":snapshot},to=_conversation_room(str(conv["id"])))
    except Exception:
        logger.warning("Media notification unavailable")
    return jsonify(ok=True,message=message)

@messages_bp.get("/media/<int:mid>")
def get_chat_media(mid):
    from flask import send_file
    uid,err=_require_auth()
    if err: abort(401)
    with _db() as conn:
        msg=get_message(conn,mid)
        if not msg or uid not in (msg["sender_id"],msg["recipient_id"]) or msg.get("deleted_at") or msg.get("deleted_for_everyone_at") or msg["message_type"] not in ("image","file","video") or msg["attachment_url"]!=url_for("messages_bp.get_chat_media",mid=mid):
            abort(404)
        mime=msg["attachment_mime"]
        name=msg["attachment_name"]
    path=_chat_media_path(mid)
    if not path.is_file() or mime not in ("image/jpeg","application/pdf","video/mp4"): abort(404)
    response=send_file(path,mimetype=mime,as_attachment=mime=="application/pdf",download_name=name,conditional=True)
    response.cache_control.no_store=True
    response.headers["X-Content-Type-Options"]="nosniff"
    return response

@messages_bp.post("/api/message/<int:mid>/forward")
def forward_chat_message(mid):
    from uuid import UUID
    uid,err=_require_auth()
    if err: return jsonify(error="Authentication required"),401
    if not _rate_check("messages_send",20,60): return jsonify(error="Rate limit reached"),429
    data=request.get_json(silent=True) or {}
    try:
        key=str(UUID(data.get("idempotency_key","")))
        recipient=data.get("recipient","").strip()
    except (ValueError,TypeError,AttributeError):
        return jsonify(error="Invalid forwarding request"),400
    with _db() as conn, conn.cursor() as cur:
        original=get_message(conn,mid)
        if not original or uid not in (original["sender_id"],original["recipient_id"]) or original.get("deleted_at") or original.get("deleted_for_everyone_at") or original.get("is_draft") or original["message_type"]!="text" or original.get("attachment_url"):
            return jsonify(error="Message unavailable for forwarding"),404
        conv,peer,reason=get_conversation(conn,uid,recipient)
        if reason: return jsonify(error=reason),403
        cur.execute("SELECT pg_advisory_xact_lock(hashtext(%s),%s)",(key,uid))
        cur.execute("SELECT id,recipient_id,forwarded_from_id FROM messages WHERE sender_id=%s AND client_request_id=%s",(uid,key))
        existing=cur.fetchone()
        if existing:
            if existing[1:]!=(peer,mid): return jsonify(error="Request identifier already used"),409
            new_id=existing[0]
        else:
            result=send_message(conn,uid,peer,original["content"],idempotency_key=key)
            if not result.get("ok"): return jsonify(error=result.get("error")),403
            new_id=result["message_id"]
            cur.execute("UPDATE messages SET forwarded_from_id=%s WHERE id=%s AND sender_id=%s",(mid,new_id,uid))
        message=_serialize_message(conn,new_id)
        snapshot=get_conversation_snapshot(conn,str(conv["id"]),uid)
    try:
        socketio.emit("messaging:new_message",{"message":message,"conversation":snapshot},to=_conversation_room(str(conv["id"])))
    except Exception:
        logger.warning("Forward notification unavailable")
    return jsonify(ok=True,message=message)

@messages_bp.route("/groups", methods=["GET","POST"])
def group_directory():
    uid,err=_require_auth()
    if err: return err
    with _db() as conn, conn.cursor() as cur:
        from services.authz_service import member_access
        if not member_access(conn,uid)[0]: abort(403)
        if request.method=="POST":
            if not _rate_check("group_create",5,60): abort(429)
            name=request.form.get("name","").strip()
            if request.form.get("action") not in ("accept","decline") and (not name or len(name)>80): abort(400)
            if request.form.get("action") in ("accept","decline"):
                gid=request.form.get("group_id",type=int)
                cur.execute("SELECT owner_id FROM chat_groups WHERE id=%s FOR UPDATE",(gid,))
                if not cur.fetchone(): abort(404)
                cur.execute("DELETE FROM chat_group_invites WHERE group_id=%s AND user_id=%s AND created_at>now()-interval '7 days' RETURNING inviter_id",(gid,uid))
                invite=cur.fetchone()
                if not invite: abort(404)
                if request.form.get("action")=="accept":
                    from services.messaging_service import _user_can_message
                    cur.execute("SELECT 1 FROM chat_group_bans WHERE group_id=%s AND user_id=%s",(gid,uid))
                    if cur.fetchone(): abort(403)
                    cur.execute("SELECT 1 FROM chat_group_members WHERE group_id=%s AND user_id=%s",(gid,invite[0]))
                    if not cur.fetchone(): abort(403)
                    if not _user_can_message(conn,invite[0],uid)[0]: abort(403)
                    cur.execute("SELECT count(*) FROM chat_group_members WHERE group_id=%s",(gid,))
                    if cur.fetchone()[0]>=50: abort(400)
                    cur.execute("INSERT INTO chat_group_members(group_id,user_id) VALUES(%s,%s) ON CONFLICT DO NOTHING",(gid,uid))
                return redirect(url_for("messages_bp.group_directory"))
            cur.execute("INSERT INTO chat_groups(owner_id,name,description) VALUES(%s,%s,%s) RETURNING id",(uid,name,request.form.get("description","").strip()[:300]))
            gid=cur.fetchone()[0]
            cur.execute("INSERT INTO chat_group_members(group_id,user_id) VALUES(%s,%s)",(gid,uid))
            return redirect(url_for("messages_bp.group_thread",gid=gid))
        cur.execute("SELECT g.id,g.name,g.description FROM chat_groups g JOIN chat_group_members m ON m.group_id=g.id WHERE m.user_id=%s ORDER BY g.id DESC LIMIT 100",(uid,))
        groups=cur.fetchall()
        cur.execute("SELECT g.id,g.name,u.username FROM chat_group_invites i JOIN chat_groups g ON g.id=i.group_id JOIN users u ON u.id=i.inviter_id WHERE i.user_id=%s AND i.created_at>now()-interval '7 days' ORDER BY i.created_at DESC LIMIT 100",(uid,))
        invites=cur.fetchall()
    return render_template("messages/groups.html",groups=groups,invites=invites)

@messages_bp.route("/groups/<int:gid>",methods=["GET","POST"])
def group_thread(gid):
    from services.messaging_service import _user_can_message
    uid,err=_require_auth()
    if err: return err
    with _db() as conn,conn.cursor() as cur:
        from services.authz_service import member_access
        if not member_access(conn,uid)[0]: abort(403)
        cur.execute("SELECT g.name,g.description,g.owner_id,g.avatar IS NOT NULL FROM chat_groups g JOIN chat_group_members m ON m.group_id=g.id WHERE g.id=%s AND m.user_id=%s FOR UPDATE OF g",(gid,uid))
        group=cur.fetchone()
        if not group: abort(404)
        owner=group[2]==uid
        cur.execute("SELECT is_admin,muted FROM chat_group_members WHERE group_id=%s AND user_id=%s",(gid,uid))
        role=cur.fetchone()
        admin=owner or bool(role[0])
        muted=role[1]
        if request.method=="POST":
            if not _rate_check("group_action",20,60): abort(429)
            action=request.form.get("action")
            if action in ("mute","unmute"):
                cur.execute("UPDATE chat_group_members SET muted=%s WHERE group_id=%s AND user_id=%s",(action=="mute",gid,uid))
            elif action in ("react","pin","unpin"):
                mid=request.form.get("message_id",type=int)
                cur.execute("SELECT m.id FROM chat_group_messages m JOIN chat_group_members v ON v.group_id=m.group_id AND v.user_id=%s WHERE m.group_id=%s AND m.id=%s AND m.created_at>=v.joined_at",(uid,gid,mid))
                if not cur.fetchone(): abort(404)
                if action=="react":
                    emoji=request.form.get("emoji","")
                    if emoji not in ("👍","❤️","😂","😮","😢","🔥",""): abort(400)
                    if emoji:
                        cur.execute("INSERT INTO chat_group_reactions(message_id,user_id,emoji) VALUES(%s,%s,%s) ON CONFLICT(message_id,user_id) DO UPDATE SET emoji=EXCLUDED.emoji",(mid,uid,emoji))
                    else:
                        cur.execute("DELETE FROM chat_group_reactions WHERE message_id=%s AND user_id=%s",(mid,uid))
                else:
                    if not admin: abort(403)
                    if action=="pin":
                        cur.execute("UPDATE chat_group_messages SET pinned=FALSE WHERE group_id=%s AND pinned",(gid,))
                    cur.execute("UPDATE chat_group_messages SET pinned=%s WHERE group_id=%s AND id=%s",(action=="pin",gid,mid))
            elif action=="send":
                content=request.form.get("content","").strip()
                if not content or len(content)>4000: abort(400)
                cur.execute("INSERT INTO chat_group_messages(group_id,sender_id,content) VALUES(%s,%s,%s) RETURNING id",(gid,uid,content))
                _notify_group(conn,gid,uid,cur.fetchone()[0])
            elif action=="attachment":
                from uuid import UUID
                try:
                    key=str(UUID(request.form["upload_key"])) if request.form.get("upload_key") else None
                except ValueError: abort(400)
                cur.execute("SELECT id FROM chat_group_messages WHERE group_id=%s AND sender_id=%s AND upload_key=%s",(gid,uid,key))
                if not cur.fetchone():
                    raw,mime,name=_group_attachment_upload()
                    cur.execute("INSERT INTO chat_group_messages(group_id,sender_id,content,attachment,attachment_mime,attachment_name,upload_key) VALUES(%s,%s,%s,%s,%s,%s,%s) RETURNING id",(gid,uid,name,raw,mime,name,key))
                    _notify_group(conn,gid,uid,cur.fetchone()[0])
            elif action in ("photo","avatar"):
                if action=="avatar" and not admin: abort(403)
                raw=_group_photo_upload()
                if action=="avatar":
                    cur.execute("UPDATE chat_groups SET avatar=%s WHERE id=%s",(raw,gid))
                else:
                    cur.execute("INSERT INTO chat_group_messages(group_id,sender_id,content,photo) VALUES(%s,%s,%s,%s) RETURNING id",(gid,uid,"Shared photo",raw))
                    _notify_group(conn,gid,uid,cur.fetchone()[0])
            elif action=="settings" and admin:
                name=request.form.get("name","").strip()
                description=request.form.get("description","").strip()
                if not name or len(name)>80 or len(description)>300: abort(400)
                cur.execute("UPDATE chat_groups SET name=%s,description=%s WHERE id=%s",(name,description,gid))
            elif action=="transfer" and owner:
                target=request.form.get("member",type=int)
                if not target or target==uid: abort(400)
                cur.execute("SELECT 1 FROM chat_group_members WHERE group_id=%s AND user_id=%s",(gid,target))
                if not cur.fetchone(): abort(400)
                if not _user_can_message(conn,uid,target)[0]: abort(403)
                cur.execute("UPDATE chat_groups SET owner_id=%s WHERE id=%s AND owner_id=%s",(target,gid,uid))
            elif action in ("promote","demote") and owner:
                target=request.form.get("member",type=int)
                if not target or target==uid: abort(400)
                cur.execute("UPDATE chat_group_members SET is_admin=%s WHERE group_id=%s AND user_id=%s",(action=="promote",gid,target))
                if not cur.rowcount: abort(404)
            elif action in ("report_group","report_message"):
                reason=request.form.get("reason","")
                details=request.form.get("details","").strip()
                if reason not in ("harassment","spam","threats","sexual_content","other") or len(details)>500: abort(400)
                if not _rate_check("group_report",5,3600): abort(429)
                mid=None
                if action=="report_message":
                    mid=request.form.get("message_id",type=int)
                    cur.execute("SELECT 1 FROM chat_group_messages m JOIN chat_group_members v ON v.group_id=m.group_id AND v.user_id=%s WHERE m.group_id=%s AND m.id=%s AND m.created_at>=v.joined_at",(uid,gid,mid))
                    if not cur.fetchone(): abort(404)
                cur.execute("INSERT INTO chat_group_reports(group_id,reporter_id,reason,details,message_id) VALUES(%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING",(gid,uid,reason,details,mid))
                return redirect(url_for("messages_bp.group_thread",gid=gid,reported=1))
            elif action in ("ban","unban") and owner:
                target=request.form.get("member",type=int)
                if not target or target==uid: abort(400)
                if action=="ban":
                    cur.execute("DELETE FROM chat_group_members WHERE group_id=%s AND user_id=%s RETURNING user_id",(gid,target))
                    if not cur.fetchone(): abort(404)
                    cur.execute("DELETE FROM chat_group_invites WHERE group_id=%s AND user_id=%s",(gid,target))
                    cur.execute("INSERT INTO chat_group_bans(group_id,user_id,banned_by) VALUES(%s,%s,%s) ON CONFLICT DO NOTHING",(gid,target,uid))
                else:
                    cur.execute("DELETE FROM chat_group_bans WHERE group_id=%s AND user_id=%s",(gid,target))
                    if not cur.rowcount: abort(404)
            elif action=="revoke_invite" and admin:
                target=request.form.get("member",type=int)
                cur.execute("DELETE FROM chat_group_invites WHERE group_id=%s AND user_id=%s",(gid,target))
                if not cur.rowcount: abort(404)
            elif action=="add" and admin:
                cur.execute("SELECT u.id FROM users u JOIN friends f ON f.user_one=LEAST(u.id,%s) AND f.user_two=GREATEST(u.id,%s) WHERE lower(u.username)=lower(%s)",(uid,uid,request.form.get("username","").strip().lstrip("@")))
                peer=cur.fetchone()
                if not peer or not _user_can_message(conn,uid,peer[0])[0]: abort(403)
                cur.execute("SELECT 1 FROM chat_group_bans WHERE group_id=%s AND user_id=%s",(gid,peer[0]))
                if cur.fetchone(): abort(403)
                cur.execute("SELECT count(*) FROM chat_group_members WHERE group_id=%s",(gid,))
                if cur.fetchone()[0]>=50: abort(400)
                cur.execute("INSERT INTO chat_group_invites(group_id,user_id,inviter_id) SELECT %s,%s,%s WHERE NOT EXISTS(SELECT 1 FROM chat_group_members WHERE group_id=%s AND user_id=%s) ON CONFLICT (group_id,user_id) DO UPDATE SET created_at=now(),inviter_id=EXCLUDED.inviter_id WHERE chat_group_invites.created_at<=now()-interval '7 days'",(gid,peer[0],uid,gid,peer[0]))
            elif action=="remove" and admin:
                target=request.form.get("member",type=int)
                if target in (uid,group[2]): abort(400)
                if not owner:
                    cur.execute("SELECT is_admin FROM chat_group_members WHERE group_id=%s AND user_id=%s",(gid,target))
                    role=cur.fetchone()
                    if not role or role[0]: abort(403)
                cur.execute("DELETE FROM chat_group_members WHERE group_id=%s AND user_id=%s",(gid,target))
            elif action=="leave" and not owner:
                cur.execute("DELETE FROM chat_group_members WHERE group_id=%s AND user_id=%s",(gid,uid))
                return redirect(url_for("messages_bp.group_directory"))
            else: abort(403)
            if action in ("settings","avatar","transfer","promote","demote","ban","unban","remove","add","revoke_invite"):
                audit_target=peer[0] if action=="add" else request.form.get("member",type=int) if action in ("transfer","promote","demote","ban","unban","remove","revoke_invite") else None
                cur.execute("INSERT INTO chat_group_audit(group_id,actor_id,target_id,action) VALUES(%s,%s,%s,%s)",(gid,uid,audit_target,action))
            return redirect(url_for("messages_bp.group_thread",gid=gid))
        cur.execute("SELECT u.id,u.username,m.is_admin FROM chat_group_members m JOIN users u ON u.id=m.user_id WHERE m.group_id=%s ORDER BY m.joined_at",(gid,))
        members=cur.fetchall()
        audit=[]
        if owner:
            cur.execute("SELECT a.action,actor.username,target.username,a.created_at FROM chat_group_audit a LEFT JOIN users actor ON actor.id=a.actor_id LEFT JOIN users target ON target.id=a.target_id WHERE a.group_id=%s ORDER BY a.id DESC LIMIT 100",(gid,))
            audit=cur.fetchall()
        bans=[]
        if owner:
            cur.execute("SELECT b.user_id,u.username FROM chat_group_bans b JOIN users u ON u.id=b.user_id WHERE b.group_id=%s ORDER BY b.created_at DESC LIMIT 100",(gid,))
            bans=cur.fetchall()
        pending=[]
        if admin:
            cur.execute("SELECT i.user_id,u.username,i.created_at+interval '7 days' FROM chat_group_invites i JOIN users u ON u.id=i.user_id WHERE i.group_id=%s AND i.created_at>now()-interval '7 days' ORDER BY i.created_at DESC LIMIT 100",(gid,))
            pending=cur.fetchall()
        cur.execute("SELECT u.username,m.content,m.created_at FROM chat_group_messages m JOIN users u ON u.id=m.sender_id JOIN chat_group_members viewer ON viewer.group_id=m.group_id AND viewer.user_id=%s WHERE m.group_id=%s AND m.created_at>=viewer.joined_at ORDER BY m.id DESC LIMIT 100",(uid,gid))
        messages=list(reversed(cur.fetchall()))
    return render_template("messages/group_thread.html",group=group,gid=gid,owner=owner,admin=admin,members=members,messages=messages,user_id=uid,muted=muted,pending=pending,bans=bans,audit=audit)

@messages_bp.get("/groups/<int:gid>/updates")
def group_updates(gid):
    uid,err=_require_auth()
    if err: return jsonify(error="Authentication required"),401
    with _db() as conn,conn.cursor() as cur:
        from services.authz_service import member_access
        if not member_access(conn,uid)[0]: abort(403)
        cur.execute("SELECT 1 FROM chat_group_members WHERE group_id=%s AND user_id=%s",(gid,uid))
        if not cur.fetchone(): abort(404)
        cur.execute("SELECT m.id,u.username,m.content,m.created_at,m.photo IS NOT NULL,m.pinned,COALESCE((SELECT jsonb_object_agg(emoji,n) FROM (SELECT emoji,count(*) n FROM chat_group_reactions WHERE message_id=m.id GROUP BY emoji) counts),'{}'::jsonb),m.attachment_mime,m.attachment_name FROM chat_group_messages m JOIN users u ON u.id=m.sender_id JOIN chat_group_members v ON v.group_id=m.group_id AND v.user_id=%s WHERE m.group_id=%s AND m.created_at>=v.joined_at ORDER BY m.pinned DESC,m.id DESC LIMIT 100",(uid,gid))
        rows=sorted(cur.fetchall(),key=lambda r:r[0])
    response=jsonify(messages=[{"id":r[0],"username":r[1],"content":r[2],"time":r[3].strftime("%H:%M"),"photo":url_for("messages_bp.group_photo",gid=gid,mid=r[0]) if r[4] else None,"pinned":r[5],"reactions":r[6],"attachment":url_for("messages_bp.group_attachment",gid=gid,mid=r[0]) if r[7] else None,"mime":r[7],"name":r[8]} for r in rows])
    response.headers["Cache-Control"]="private, no-store"
    return response

def _group_photo_upload():
    import io
    from PIL import Image,ImageOps
    if request.content_length and request.content_length>9*1024*1024: abort(413)
    f=request.files.get("photo")
    raw=f.stream.read(8*1024*1024+1) if f else b""
    if not raw or len(raw)>8*1024*1024: abort(400)
    try:
        with Image.open(io.BytesIO(raw)) as im:
            if im.format not in ("JPEG","PNG","WEBP") or im.width*im.height>24000000: abort(400)
            im=ImageOps.exif_transpose(im).convert("RGB")
            im.thumbnail((1280,1280))
            out=io.BytesIO()
            im.save(out,"JPEG",quality=80)
            raw=out.getvalue()
    except (OSError,ValueError,Image.DecompressionBombError): abort(400)
    if len(raw)>1048576: abort(400)
    return raw

@messages_bp.get("/groups/<int:gid>/photo/<int:mid>")
def group_photo(gid,mid):
    return _group_image(gid,mid)

@messages_bp.get("/groups/<int:gid>/avatar")
def group_avatar(gid):
    return _group_image(gid,None)

def _group_image(gid,mid):
    import io
    from flask import send_file
    from services.authz_service import member_access
    uid,err=_require_auth()
    if err: abort(401)
    with _db() as conn,conn.cursor() as cur:
        if not member_access(conn,uid)[0]: abort(403)
        if mid is None:
            cur.execute("SELECT g.avatar FROM chat_groups g JOIN chat_group_members v ON v.group_id=g.id WHERE g.id=%s AND v.user_id=%s",(gid,uid))
        else:
            cur.execute("SELECT m.photo FROM chat_group_messages m JOIN chat_group_members v ON v.group_id=m.group_id WHERE m.group_id=%s AND m.id=%s AND v.user_id=%s AND m.created_at>=v.joined_at",(gid,mid,uid))
        row=cur.fetchone()
        if not row or not row[0]: abort(404)
    response=send_file(io.BytesIO(bytes(row[0])),mimetype="image/jpeg")
    response.headers["Cache-Control"]="private, no-store"
    response.headers["X-Content-Type-Options"]="nosniff"
    return response

def _notify_group(conn,gid,uid,mid):
    from services.notification_service import create_notification
    from services.messaging_service import is_blocked
    from services.authz_service import member_access
    with conn.cursor() as cur:
        cur.execute("SELECT user_id FROM chat_group_members WHERE group_id=%s AND user_id<>%s AND NOT muted",(gid,uid))
        recipients=cur.fetchall()
    for (peer,) in recipients:
        if not member_access(conn,peer)[0] or is_blocked(conn,uid,peer) or is_blocked(conn,peer,uid): continue
        create_notification(conn,peer,"message","New group message",message="Open your group chat to view it.",actor_id=uid,link_url=f"/messages/groups/{gid}",dedupe_key=f"group-message:{mid}")

def _group_attachment_upload():
    import subprocess,shutil
    from werkzeug.utils import secure_filename
    if request.content_length and request.content_length>9*1024*1024: abort(413)
    f=request.files.get("file")
    raw=f.stream.read(8388609) if f else b""
    if not raw or len(raw)>8388608: abort(400)
    name=secure_filename(f.filename or "attachment")[:90] or "attachment"
    kind=request.form.get("kind")
    if kind=="document":
        if not raw.startswith(b"%PDF-"): abort(415)
        return raw,"application/pdf",name.rsplit(".",1)[0]+".pdf"
    fmt="mov" if raw[4:8]==b"ftyp" else "matroska" if raw.startswith(bytes.fromhex("1a45dfa3")) else "ogg" if raw.startswith(b"OggS") else None
    if not fmt or kind not in ("video","voice"): abort(415)
    args=[shutil.which("ffmpeg") or "/usr/local/bin/ffmpeg","-nostdin","-v","error","-protocol_whitelist","pipe","-threads","1","-f",fmt,"-i","pipe:0"]
    if kind=="voice":
        args+=["-map","0:a:0","-vn","-t","120","-ac","1","-ar","24000","-b:a","48k","-f","mp3","pipe:1"]
        mime,ext="audio/mpeg",".mp3"
    else:
        args+=["-map","0:v:0","-map","0:a:0?","-t","30","-vf","scale=720:720:force_original_aspect_ratio=decrease:force_divisible_by=2","-c:v","libx264","-threads","1","-preset","fast","-b:v","1000k","-maxrate","1500k","-bufsize","2000k","-c:a","aac","-b:a","64k","-movflags","frag_keyframe+empty_moov","-f","mp4","pipe:1"]
        mime,ext="video/mp4",".mp4"
    try:
        out=subprocess.run(args,input=raw,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,check=True,timeout=35).stdout
    except (OSError,subprocess.SubprocessError): abort(422)
    if len(out)<300 or len(out)>8388608: abort(422)
    return out,mime,name.rsplit(".",1)[0]+ext

@messages_bp.get("/groups/<int:gid>/attachment/<int:mid>")
def group_attachment(gid,mid):
    import io
    from flask import send_file
    from services.authz_service import member_access
    uid,err=_require_auth()
    if err: abort(401)
    with _db() as conn,conn.cursor() as cur:
        if not member_access(conn,uid)[0]: abort(403)
        cur.execute("SELECT m.attachment,m.attachment_mime,m.attachment_name FROM chat_group_messages m JOIN chat_group_members v ON v.group_id=m.group_id WHERE m.group_id=%s AND m.id=%s AND v.user_id=%s AND m.created_at>=v.joined_at",(gid,mid,uid))
        row=cur.fetchone()
        if not row or not row[0] or row[1] not in ("video/mp4","audio/mpeg","application/pdf"): abort(404)
    response=send_file(io.BytesIO(bytes(row[0])),mimetype=row[1],download_name=row[2],as_attachment=row[1]=="application/pdf",conditional=True)
    response.headers["Cache-Control"]="private, no-store"
    response.headers["X-Content-Type-Options"]="nosniff"
    return response

@messages_bp.get("/groups/<int:gid>/history")
def group_history(gid):
    from services.authz_service import member_access
    uid,err=_require_auth()
    if err: return jsonify(error="Authentication required"),401
    term=request.args.get("q","").strip()[:100]
    before=request.args.get("before",type=int)
    if before is not None and before<=0: abort(400)
    with _db() as conn,conn.cursor() as cur:
        if not member_access(conn,uid)[0]: abort(403)
        cur.execute("SELECT 1 FROM chat_group_members WHERE group_id=%s AND user_id=%s",(gid,uid))
        if not cur.fetchone(): abort(404)
        cur.execute("""SELECT m.id,u.username,m.content,m.created_at,m.photo IS NOT NULL,m.attachment_mime,m.attachment_name
            FROM chat_group_messages m JOIN users u ON u.id=m.sender_id
            JOIN chat_group_members v ON v.group_id=m.group_id AND v.user_id=%s
            WHERE m.group_id=%s AND m.created_at>=v.joined_at
            AND (%s::bigint IS NULL OR m.id<%s::bigint)
            AND (%s='' OR strpos(lower(m.content),lower(%s))>0)
            ORDER BY m.id DESC LIMIT 51""",(uid,gid,before,before,term,term))
        rows=cur.fetchall()
    more=len(rows)>50
    rows=rows[:50]
    response=jsonify(messages=[dict(id=r[0],username=r[1],content=r[2],time=r[3].isoformat(),photo=url_for("messages_bp.group_photo",gid=gid,mid=r[0]) if r[4] else None,attachment=url_for("messages_bp.group_attachment",gid=gid,mid=r[0]) if r[5] else None,name=r[6]) for r in rows],next_before=rows[-1][0] if more else None)
    response.headers["Cache-Control"]="private, no-store"
    return response
