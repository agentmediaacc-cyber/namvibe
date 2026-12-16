from unittest.mock import Mock

import pytest

from api_routes import pink_friday as pink


@pytest.mark.parametrize("phase,video,on", [
    ("casting", True, False), ("live", False, False),
    ("live", True, True), ("closed", True, False),
])
def test_air_status(phase, video, on):
    db = Mock()
    db.execute.return_value.fetchone.return_value = (1, 1, 1, phase, None, 5, video, 2)
    assert pink.current(db)["on"] is on


def test_anonymous_viewer_cannot_enter():
    db = Mock()
    assert pink.profile(db, None) is None
    assert pink.entry(db, {}, None) is None
    db.execute.assert_not_called()


def test_national_casting():
    assert len(set(pink.REGIONS)) == 14
    assert pink.ZONE.key == "Africa/Windhoek"

from datetime import date
from services.pink_matching import GOALS, QUESTIONS, parse, similarity


def form():
    return dict(goal=GOALS[0], min_age="18", max_age="85", area="all",
                **{f"q{i}":"3" for i in range(30)})


@pytest.mark.parametrize("key,value",[("min_age","17"),("min_age","90"),("q29",""),("q0","6"),
                                       ("q4","0"),("goal","unknown"),("area","")])
def test_bad_quiz(key,value):
    with pytest.raises(ValueError):
        parse({**form(),key:value})


def test_rank():
    assert len(set(QUESTIONS))==30
    assert len(parse(form())[-1])==30
    a=dict(display_name="A",active=True,birth_date=date(1997,1,1),gender="a",interested_in=["b"],
           interests=["music"],location="X",relationship_goal="dating",bio="a",photo_key="a",
           goal=GOALS[0],region="Khomas",min_age=18,max_age=60,local_only=False,answers=[1]*30)
    b=dict(a,gender="b",interested_in=["a"],region="Erongo")
    assert similarity(a,b)==similarity(b,a)==100
    assert similarity(a,dict(b,answers=[3]*30))==50
    assert similarity(a,dict(b,answers=[5]*30))==0
    for mismatch in [dict(local_only=True),dict(min_age=70),dict(goal=GOALS[1]),dict(interested_in=["b"]),
                     dict(active=False),dict(answers=None)]:
        assert similarity(a,dict(b,**mismatch)) is None
        assert similarity(dict(b,**mismatch),a) is None

def test_host_can_only_mute_confirmed_tracks(monkeypatch):
    from contextlib import nullcontext
    from flask import Flask, session
    from types import SimpleNamespace
    from unittest.mock import AsyncMock
    from werkzeug.exceptions import Forbidden
    from services import livekit_service
    from livekit import api

    app=Flask(__name__)
    app.secret_key="test-only"
    db=Mock()
    db.execute.return_value.fetchone.return_value=("room",)
    client=AsyncMock()
    client.room.get_participant.return_value=SimpleNamespace(tracks=[
        SimpleNamespace(type=api.TrackType.AUDIO,muted=False,sid="mic"),
        SimpleNamespace(type=api.TrackType.VIDEO,muted=False,sid="cam")])
    monkeypatch.setattr(pink,"_db",lambda:nullcontext(db))
    monkeypatch.setattr(pink,"current",lambda db:dict(phase="live",host=3,stream=8))
    monkeypatch.setattr(pink,"lineup",lambda *args:[(7,"guest","","player",True,None)])
    monkeypatch.setattr(pink,"_rate_check",lambda *args:True)
    monkeypatch.setattr(livekit_service,"_async_api",lambda:client)
    for kind,sid in [("audio","mic"),("video","cam")]:
        with app.test_request_context("/",method="POST",json=dict(target=7,stream=8,kind=kind)):
            session["user_id"]=4
            with pytest.raises(Forbidden):
                pink.mute_track()
            session["user_id"]=3
            assert pink.mute_track()["ok"]
            req=client.room.mute_published_track.await_args.args[0]
            assert req.muted and req.track_sid==sid and req.identity=="guest"


@pytest.mark.parametrize("slots",[0,31,1])
def test_reject_invalid_or_overbooked_capacity(monkeypatch,slots):
    from flask import Flask
    app=Flask(__name__)
    monkeypatch.setattr(pink,"lineup",lambda *args:[(1,"","","player"),(2,"","","player")])
    with app.test_request_context("/",method="POST",data=dict(action="capacity",show=1,edition="National",slots=slots)):
        with pytest.raises(ValueError):
            pink.run_action(Mock(),dict(id=1,phase="casting"),99)

def test_episode_urls_and_names():
    windhoek=pink.describe(dict(id=9,season=1,episode=2,city="Windhoek",edition="Khomas"))
    assert windhoek["title"]=="Windhoek Night"
    assert windhoek["url"]=="/pink-friday/windhoek-night"
    returning=pink.describe(dict(id=10,season=2,episode=2,city="Windhoek",edition="Khomas"))
    assert returning["url"]=="/pink-friday?episode=10"
    assert pink.describe(dict(id=1,season=1,episode=1))["title"]=="National premiere"


def test_city_restrictions():
    from flask import Flask
    app=Flask(__name__)
    show=dict(id=2,phase="casting",season=1,city="Windhoek",edition="Khomas")
    with app.test_request_context("/",method="POST",data=dict(action="capacity",show=2,edition="National",slots=6)):
        with pytest.raises(ValueError,match="fixed region"):
            pink.run_action(Mock(),show,99)
    with app.test_request_context("/",method="POST",data=dict(action="plan",show=2,region="Erongo",city="Windhoek")):
        with pytest.raises(ValueError,match="Khomas"):
            pink.run_action(Mock(),show,99)


def test_block_two_simultaneous_episodes():
    from flask import Flask
    app=Flask(__name__)
    with app.test_request_context("/",method="POST",data=dict(action="start",show=2)):
        with pytest.raises(ValueError,match="current broadcast"):
            pink.run_action(Mock(),dict(id=2,phase="casting"),99)
