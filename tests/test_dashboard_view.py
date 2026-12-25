from lac import LEVELS, outputs
from lac.samples import FILES
from lac.service import analyze_texts


def test_display_frame_renames_and_keeps_content(cfg):
    frame = outputs.events_frame(analyze_texts({n: b() for n, b in FILES.items()}, cfg, year=2026)["events"])
    shown = outputs.display_frame(frame)
    assert list(shown.columns)[:5] == ["順位", "優先級", "嚴重度", "設備", "事件說明"]
    assert len(shown) == len(frame)
    for source, label in outputs.DISPLAY_COLUMNS.items():
        assert shown[label].tolist() == frame[source].tolist()


def test_display_frame_accepts_no_events():
    assert outputs.display_frame(outputs.events_frame([])).empty


def test_bar_spec_starts_at_zero_in_given_order_without_zoom():
    order = list(reversed(LEVELS))
    spec = outputs.bar_spec(order)
    assert spec["encoding"]["x"]["sort"] == order and spec["encoding"]["y"]["scale"]["zero"] is True
    assert "params" not in spec and "selection" not in spec
