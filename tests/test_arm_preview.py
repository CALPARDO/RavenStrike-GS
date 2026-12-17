"""Local-only UR5e preview and input tests."""

import pytest

from arm_preview import JOINTS, Gesture, LocalPad, landmarks, pose


def test_nominal_ur5e_geometry_and_wrist_roll():
    points, mark = landmarks((0,) * 6)
    rolled, end = landmarks((0, 0, 0, 0, 0, 90))
    assert points[-1].toTuple() == pytest.approx((-817.2, -232.9, 62.8), abs=.001)
    assert (points[-1] - rolled[-1]).length() < .001
    assert (end - mark).length() > 70


def test_pose_requires_complete_powered_sample():
    rows = dict.fromkeys(JOINTS, "+10.00° · 23.5 °C")
    assert not pose(rows)
    rows["Power / program"] = "On · stopped"
    assert pose(rows) == (10.,) * 6
    for invalid in ("—", "nan", "+360.01° · 23.5 °C", "0.0"):
        assert not pose({**rows, "Base": invalid})
    del rows["Elbow"]
    assert not pose(rows)


def test_gesture_requires_neutral_and_single_input():
    pad = Gesture()
    for axes, expected in (
        ((1, 0, 0), ("select", -1)), ((0, .9, 0), ("select", 1)),
        ((0, 0, -.8), ("step", -1)), ((0, 0, .8), ("step", 1)),
    ):
        assert pad.sample(*axes) is None
        assert pad.sample(0, .05, -.1) is None
        assert pad.sample(*axes) == expected
        for _ in range(10):
            assert pad.sample(*axes) is None
    for axes in ((1, 1, 0), (.3, 0, 1)):
        pad.sample(0, 0, 0)
        assert pad.sample(*axes) is None
        assert pad.sample(1, 0, 0) is None


def test_sdl_virtual_pad():
    import sdl2 as s

    assert s.SDL_InitSubSystem(s.SDL_INIT_GAMECONTROLLER) == 0
    index = -1
    pad = None
    try:
        if any(s.SDL_IsGameController(i) for i in range(s.SDL_NumJoysticks())):
            pytest.skip("Virtual controller test requires no physical gamepad")
        index = s.SDL_JoystickAttachVirtual(s.SDL_JOYSTICK_TYPE_GAMECONTROLLER, 6, 15, 0)
        assert index >= 0
        pad = LocalPad()
        joystick = s.SDL_GameControllerGetJoystick(pad.device)
        assert s.SDL_JoystickSetVirtualAxis(joystick, 0, 30000) == 0
        assert pad.read()[2] > .8
        assert s.SDL_JoystickSetVirtualAxis(joystick, 4, 30000) == 0
        assert pad.read()[0] > .8
        assert s.SDL_JoystickDetachVirtual(index) == 0
        index = -1
        with pytest.raises(OSError):
            pad.read()
    finally:
        if pad:
            pad.close()
        if index >= 0:
            s.SDL_JoystickDetachVirtual(index)
        s.SDL_QuitSubSystem(s.SDL_INIT_GAMECONTROLLER)
