"""
NamVibe AI Service
Provider-agnostic AI layer for profile intelligence.

Supported providers (checked in order):
  1. OpenAI     (OPENAI_API_KEY)
  2. Anthropic  (ANTHROPIC_API_KEY)
  3. Google      (GOOGLE_API_KEY / GEMINI_API_KEY)
  4. None        -> all functions return available=False

Security rules:
  - Never sends: id, email, password_hash, phone, ip_address,
    session tokens, moderation history, fraud_indicators, risk_score,
    wallet amounts, latitude, longitude.
"""
import os
import logging
import json
from datetime import datetime

logger = logging.getLogger("namvibe.ai")

PROVIDER = None

_BLOCKED_FIELDS = {
    "id", "user_id", "email", "password", "password_hash",
    "phone", "phone_number", "ip_address", "ip",
    "session_token", "token", "token_hash", "latitude", "longitude",
    "fraud_indicators", "risk_score", "account_status",
    "warning_count", "ban_count", "report_count", "fingerprint",
}


def _detect_provider():
    global PROVIDER
    if os.getenv("OPENAI_API_KEY"):
        PROVIDER = "openai"
    elif os.getenv("ANTHROPIC_API_KEY"):
        PROVIDER = "anthropic"
    elif os.getenv("GOOGLE_API_KEY") or os.getenv("GEMINI_API_KEY"):
        PROVIDER = "google"
    else:
        PROVIDER = None

_detect_provider()


def _sanitize_for_ai(data):
    if isinstance(data, dict):
        return {k: "[REDACTED]" if k in _BLOCKED_FIELDS else _sanitize_for_ai(v)
                for k, v in data.items()}
    if isinstance(data, list):
        return [_sanitize_for_ai(item) for item in data]
    return data


def _format_profile_for_ai(profile_dict):
    if not profile_dict:
        return "No profile data available."
    lines = []
    name = profile_dict.get("first_name") or profile_dict.get("display_name") or "Member"
    lines.append(f"Name: {name}")
    if profile_dict.get("bio"):
        lines.append(f"About: {profile_dict['bio']}")
    if profile_dict.get("age"):
        lines.append(f"Age: {profile_dict['age']}")
    if profile_dict.get("gender"):
        lines.append(f"Gender: {profile_dict['gender']}")
    if profile_dict.get("location"):
        lines.append(f"Location: {profile_dict['location']}")
    if profile_dict.get("interests"):
        names = [i.get("name", "") for i in profile_dict["interests"] if i.get("name")]
        if names:
            lines.append(f"Interests: {', '.join(names)}")
    if profile_dict.get("goals"):
        labels = [g.get("label", "") for g in profile_dict["goals"] if g.get("label")]
        if labels:
            lines.append(f"Goals: {', '.join(labels)}")
    if profile_dict.get("lifestyle"):
        lc = profile_dict["lifestyle"]
        parts = []
        for k in ("smoking", "drinking", "fitness_level", "diet", "pets"):
            if lc.get(k):
                parts.append(f"{k}: {lc[k]}")
        if parts:
            lines.append(f"Lifestyle: {', '.join(parts)}")
    if profile_dict.get("personality"):
        p = profile_dict["personality"]
        parts = []
        for k in ("mbti", "love_language", "attachment_style", "communication_style"):
            if p.get(k):
                parts.append(f"{k}: {p[k]}")
        if parts:
            lines.append(f"Personality: {', '.join(parts)}")
    if profile_dict.get("prompts"):
        for pr in profile_dict["prompts"][:3]:
            lines.append(f"Q: {pr.get('prompt_text', '')}")
            lines.append(f"A: {pr.get('answer', '')}")
    return "\n".join(lines)


def _call_ai(system_prompt, user_prompt, max_tokens=1024, temperature=0.7):
    import urllib.request
    import urllib.error
    try:
        if PROVIDER == "openai":
            api_key = os.getenv("OPENAI_API_KEY")
            data = json.dumps({
                "model": "gpt-4o",
                "messages": [
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_prompt},
                ],
                "max_tokens": max_tokens,
                "temperature": temperature,
            }).encode()
            req = urllib.request.Request(
                "https://api.openai.com/v1/chat/completions",
                data=data,
                headers={"Content-Type": "application/json", "Authorization": f"Bearer {api_key}"},
            )
            with urllib.request.urlopen(req, timeout=30) as resp:
                result = json.loads(resp.read())
                return result["choices"][0]["message"]["content"]

        elif PROVIDER == "anthropic":
            api_key = os.getenv("ANTHROPIC_API_KEY")
            data = json.dumps({
                "model": "claude-sonnet-4-20250514",
                "max_tokens": max_tokens,
                "system": system_prompt,
                "messages": [{"role": "user", "content": user_prompt}],
            }).encode()
            req = urllib.request.Request(
                "https://api.anthropic.com/v1/messages",
                data=data,
                headers={"Content-Type": "application/json", "x-api-key": api_key, "anthropic-version": "2023-06-01"},
            )
            with urllib.request.urlopen(req, timeout=30) as resp:
                result = json.loads(resp.read())
                return result["content"][0]["text"]

        elif PROVIDER == "google":
            api_key = os.getenv("GOOGLE_API_KEY") or os.getenv("GEMINI_API_KEY")
            data = json.dumps({
                "contents": [{"parts": [{"text": f"{system_prompt}\n\n{user_prompt}"}]}],
                "generationConfig": {"maxOutputTokens": max_tokens, "temperature": temperature},
            }).encode()
            req = urllib.request.Request(
                f"https://generativelanguage.googleapis.com/v1beta/models/gemini-2.0-flash:generateContent?key={api_key}",
                data=data,
                headers={"Content-Type": "application/json"},
            )
            with urllib.request.urlopen(req, timeout=30) as resp:
                result = json.loads(resp.read())
                return result["candidates"][0]["content"]["parts"][0]["text"]

    except Exception as e:
        logger.error("AI call failed: %s", e)
        return None
    return None


def get_provider_status():
    return {
        "provider": PROVIDER,
        "available": PROVIDER is not None,
        "model_info": {"openai": "gpt-4o", "anthropic": "claude-sonnet-4-20250514", "google": "gemini-2.0-flash"}.get(PROVIDER),
    }


def get_profile_summary(conn, user_id):
    if not PROVIDER:
        return {"available": False, "reason": "No AI provider configured.", "summary": None, "provider": None}
    from services.profile_service import (
        get_full_profile, get_core_profile, get_user_interests,
        get_profile_goals, get_lifestyle, get_personality, get_prompts,
    )
    from services.privacy_service import get_visible_profile
    data = get_visible_profile(conn, user_id, user_id)
    if not data:
        return {"available": False, "reason": "Profile not found.", "summary": None}
    safe = _sanitize_for_ai(data)
    profile_text = _format_profile_for_ai(safe)
    system = "You are NamVibe's friendly profile writer. Write a warm, engaging 2-3 sentence summary. Be positive but authentic. Keep under 150 words."
    user = f"Summarize this dating profile member:\n\n{profile_text}"
    result = _call_ai(system, user)
    if result:
        return {"available": True, "summary": result, "generated_at": datetime.utcnow().isoformat(), "provider": PROVIDER, "cached": False}
    return {"available": False, "reason": "AI generation failed.", "summary": None, "provider": PROVIDER}


def get_conversation_starters(conn, user_a_id, user_b_id):
    if not PROVIDER:
        return {"available": False, "reason": "No AI provider configured.", "starters": [], "provider": None}
    from services.profile_service import is_blocked
    if is_blocked(conn, user_a_id, user_b_id) or is_blocked(conn, user_b_id, user_a_id):
        return {"available": False, "reason": "Cannot generate for blocked users.", "starters": []}
    from services.privacy_service import get_visible_profile
    data_a = get_visible_profile(conn, user_a_id, user_b_id)
    data_b = get_visible_profile(conn, user_b_id, user_a_id)
    safe_a = _sanitize_for_ai(data_a)
    safe_b = _sanitize_for_ai(data_b)
    text_a = _format_profile_for_ai(safe_a)
    text_b = _format_profile_for_ai(safe_b)
    system = "You are NamVibe's conversation coach. Given two dating profiles, suggest 5 specific, engaging conversation starters. Reference specific details. Be warm and playful. Format as a JSON array of objects with 'topic' and 'text' keys."
    user = f"Person A:\n{text_a}\n\nPerson B:\n{text_b}"
    result = _call_ai(system, user)
    if result:
        try:
            starters = json.loads(result)
        except (json.JSONDecodeError, TypeError):
            starters = [{"topic": "general", "text": line.strip()} for line in result.strip().split("\n") if line.strip()][:5]
        return {"available": True, "starters": starters, "generated_at": datetime.utcnow().isoformat(), "provider": PROVIDER}
    return {"available": False, "reason": "AI generation failed.", "starters": [], "provider": PROVIDER}


def get_profile_writing_help(conn, user_id):
    if not PROVIDER:
        return {"available": False, "reason": "No AI provider configured.", "provider": None}
    from services.privacy_service import get_visible_profile
    data = get_visible_profile(conn, user_id, user_id)
    safe = _sanitize_for_ai(data)
    profile_text = _format_profile_for_ai(safe)
    system = ("You are NamVibe's profile writing assistant. Given current profile data, suggest: "
              "1) A better bio (3-4 sentences, under 150 words) 2) 3 prompt suggestions 3) 2-3 tips. "
              "Return as JSON with keys: bio_suggestion, prompt_suggestions (array of {prompt, answer}), tips (array of strings).")
    user = f"Current profile:\n{profile_text}"
    result = _call_ai(system, user)
    if result:
        try:
            parsed = json.loads(result)
        except (json.JSONDecodeError, TypeError):
            parsed = {"bio_suggestion": result, "prompt_suggestions": [], "tips": []}
        parsed["available"] = True
        parsed["generated_at"] = datetime.utcnow().isoformat()
        parsed["provider"] = PROVIDER
        return parsed
    return {"available": False, "reason": "AI generation failed.", "provider": PROVIDER}


def clear_ai_cache(user_id):
    pass
