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
