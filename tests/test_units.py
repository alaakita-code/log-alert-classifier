"""同一設備上的不同無線單元與載波為獨立事件；同一單元的重複告警仍須去重。"""
import pytest

from lac import bridge, evidence, outputs, store
from lac.pipeline import unit_of
from lac.service import analyze_texts

FORMS = [
    "FieldReplaceableUnit=RRU-{} link failure", "ManagedElement=1,Equipment=1,FieldReplaceableUnit=RRU-{} fault",
    "code=HW-3001 RRU {} no response", "RRU-{} hardware fault", "RRH#{} lost", "RRU_ID={} lost",
    "GNBDUFunction=1,NRSectorCarrier={} fault", "ENodeBFunction=1,SectorCarrier={} fault",
    "MRBTS-9876/EQM-1/RMOD-{} fault",
]


def analyse(cfg, messages, host="TPE-A03-GNB01", same_second=False):
    text = "\n".join(f"2026-01-05 08:00:{0 if same_second else i:02d} ERROR [ran] host={host} {m}"
                     for i, m in enumerate(messages))
    return analyze_texts({"a.log": text}, cfg), {"a.log": text}


@pytest.mark.parametrize("form", FORMS)
def test_each_unit_is_its_own_event_and_repeats_still_collapse(cfg, form):
    events = analyse(cfg, [form.format(n) for n in (1, 2, 1, 2, 1)])[0]["events"]
    assert sorted(e["count"] for e in events) == [2, 3]
    assert len({e["event_id"] for e in events}) == 2


def test_same_unit_name_on_another_site_is_separate(cfg):
    line = "MeContext={},ManagedElement=1,Equipment=1,FieldReplaceableUnit=RRU-1 fault"
    events = analyse(cfg, [line.format("GNB1"), line.format("GNB2")], host="OSS1")[0]["events"]
    assert {e["unit_id"] for e in events} == {"GNB1-RRU-1", "GNB2-RRU-1"}


def test_cell_and_unit_are_both_kept(cfg):
    events = analyse(cfg, ["Cell 1 offline RRU-1", "Cell 1 offline RRU-2", "Cell 2 offline RRU-1"])[0]["events"]
    assert {(e["cell_id"], e["unit_id"]) for e in events} == {("1", "RRU-1"), ("1", "RRU-2"), ("2", "RRU-1")}


@pytest.mark.parametrize("message", [
    "RRU 45 C over temperature", "RRU 45°C", "RRU 48.5 V low", "RRU 80% load", "RRU restarted 3 times",
    "carrier 3500 MHz lost", "INTERRUPT 5", "MRBTS-1/LNBTS-1 fault", "Cell 1 offline",
])
def test_measurements_are_not_taken_as_units(cfg, message):
    assert unit_of(message, cfg) == ""


def test_same_second_units_survive_storage_and_platform_duplicate_check(cfg, tmp_path):
    result, _ = analyse(cfg, ["RRU-1 hardware fault", "RRU-2 hardware fault"], same_second=True)
    conn = store.connect(tmp_path / "lac.db")
    assert len(store.load_events(conn, store.save_run(conn, result))) == 2
    conn.close()
    rows, _ = bridge.build_rows(result["events"], cfg)
    assert len({(r["site_id"], r["description"], r["timestamp"]) for r in rows}) == 2


def test_unit_is_visible_in_outputs(cfg):
    result, sources = analyse(cfg, ["Cell 7 offline RRU-2"])
    assert "TPE-A03-GNB01｜小區 7 RRU-2｜Cell Offline" in outputs.render_html(result)
    assert "TPE-A03-GNB01 小區 7 RRU-2 出現" in result["events"][0]["summary"]
    assert "| 7 | RRU-2 | Cell 7 offline RRU-2 |" in evidence.to_markdown(evidence.build(result, sources))


def test_events_saved_before_unit_support_can_be_exported(cfg):
    event = analyse(cfg, ["RRU-1 hardware fault"])[0]["events"][0]
    del event["cell_id"], event["unit_id"]
    assert bridge.build_rows([event], cfg)[0][0]["description"] == "Hardware Module Fault | TPE-A03-GNB01 | x1"
