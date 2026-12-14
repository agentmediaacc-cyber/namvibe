"""Pure completion-score regression tests; no Flask app or database required."""

from services.profile_service import _completion_score


def _counts(media=0, photos=0, primary=0, prompts=0, interests=0,
            goals=0, lifestyle=0, looking_for=0, personality=0):
    return (media, photos, primary, prompts, interests, goals,
            lifestyle, looking_for, personality)


def test_blank_profile_is_zero():
    assert _completion_score({}, {}, _counts()) == 0


def test_avatar_bio_and_interests_progress_incrementally():
    assert _completion_score({"avatar": "avatar"}, {}, _counts()) == 7
    assert _completion_score(
        {"avatar": "avatar", "bio": "A bio longer than ten characters."},
        {}, _counts(),
    ) == 22
    assert _completion_score(
        {"avatar": "avatar", "bio": "A bio longer than ten characters."},
        {}, _counts(interests=3),
    ) == 27


def test_location_and_private_identity_do_not_affect_score():
    base = {"first_name": "Member", "age": 30, "gender": "female"}
    with_location = dict(base, location="Windhoek")
    with_private_dob = dict(base, location="Windhoek")
    assert _completion_score(base, {}, _counts()) == 28
    assert _completion_score(with_location, {}, _counts()) == 28
    assert _completion_score(with_private_dob, {"date_of_birth": "1996-01-01"}, _counts()) == 28


def test_fully_supported_profile_reaches_completion_without_cover():
    profile = {
        "first_name": "Member", "bio": "A bio longer than ten characters.",
        "age": 30, "gender": "female", "avatar": "avatar",
    }
    core = {"pronouns": "they/them", "occupation": "Designer",
            "education_level": "University"}
    assert _completion_score(
        profile, core,
        _counts(media=3, primary=1, prompts=3, interests=5, goals=1,
                lifestyle=1, looking_for=1, personality=1),
    ) == 100
