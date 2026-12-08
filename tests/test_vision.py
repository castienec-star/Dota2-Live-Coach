

def test_a_lone_failed_screen_grab_is_not_shown(monkeypatch, caplog):
    import sys
    import types

    from coach import vision

    def grab():
        raise OSError("screen grab failed")

    pil = types.ModuleType("PIL")
    pil.ImageGrab = types.SimpleNamespace(grab=grab)
    monkeypatch.setitem(sys.modules, "PIL", pil)
    monkeypatch.setattr(vision, "_failed", 0)
    with caplog.at_level("WARNING", logger="coach.vision"):
        assert vision.grab_screen() is None
        assert vision.grab_screen() is None
        assert not caplog.records
        assert vision.grab_screen() is None
    assert len(caplog.records) == 1
