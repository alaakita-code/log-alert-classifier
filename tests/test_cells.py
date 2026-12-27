"""不同小區為獨立事件；同一小區的重複告警仍須去重。"""
import copy
import json

import pytest
import yaml

from lac import bridge, evidence, outputs, review, store
from lac.pipeline import DEFAULT_RULES, cell_of, fingerprint, load_rules
from lac.service import analyze_texts

FORMS = [
    "radio link lost cell {}", "Cell {} offline, S1 link down", "code=RAN-3001 setup rejected cell_id={}",
    "interference high PCI={}", "NRCellDU=TPEA03{} disabled", "EUtranCellFDD=A{} disabled", "小區 {} 無話務",
    "traffic zero cellId: {}", "handover failed NCI=88{}", "release cause 5 on cell #{}",
    # Nokia
    "MRBTS-9876/LNBTS-9876/LNCEL-{} CELL FAULTY", "MRBTS-9876/NRBTS-9876/NRCELL-{} CELL FAULTY",
    "RNC-1010/WBTS-100/WCEL-{} CELL FAULTY", "BSC-1234/BCF-100/BTS-10{} CELL FAULTY",
    # Samsung、Amarisoft、srsRAN 與 3GPP 欄位
    "CELL_NUM={} out of service", "n_id_cell: {} rejected", "slot late pci=50{}:", "cellLocalId={} fault",
    "nRCellDUId={} fault", "NR Cell Identity: {} fault", "physCellId={} fault", "nRPCI={} fault",
]


def analyse(cfg, messages, host="TPE-A03-GNB01"):
    text = "\n".join(f"2026-01-05 08:{i // 60:02d}:{i % 60:02d} ERROR [ran] host={host} {m}" for i, m in enumerate(messages))
    return analyze_texts({"a.log": text}, cfg, year=2026)


@pytest.mark.parametrize("form", FORMS)
def test_each_cell_is_its_own_event_and_repeats_still_collapse(cfg, form):
    events = analyse(cfg, [form.format(n) for n in (1, 2, 1, 2, 1)])["events"]
    assert sorted(e["count"] for e in events) == [2, 3]
    assert len({e["cell_id"] for e in events}) == len({e["event_id"] for e in events}) == 2


@pytest.mark.parametrize("a,b", [
    ("MRBTS-1/LNBTS-1/LNCEL-1 fault", "MRBTS-2/LNBTS-2/LNCEL-1 fault"),
    ("MeContext=GNB1,ManagedElement=1,GNBDUFunction=1,NRCellDU=1 fault",
     "MeContext=GNB2,ManagedElement=1,GNBDUFunction=1,NRCellDU=1 fault"),
    ("cellName=NORTH fault", "cellName=SOUTH fault"),
])
def test_same_cell_number_on_another_site_is_separate(cfg, a, b):
    """同一主機轉送多台設備的告警時，小區編號相同也不可併在一起。"""
    assert sorted(e["count"] for e in analyse(cfg, [a, b, a], host="OSS1")["events"]) == [1, 2]


def test_cell_from_json_field_including_zero(cfg):
    rows = [json.dumps({"timestamp": f"2026-01-05T08:00:0{i}Z", "level": "error", "host": "H1",
                        "message": "setup rejected", "cell_id": n}) for i, n in enumerate((0, 1, 0))]
    events = analyze_texts({"a.log": "\n".join(rows)}, cfg)["events"]
    assert {e["cell_id"]: e["count"] for e in events} == {"0": 2, "1": 1}


@pytest.mark.parametrize("message", [
    "sleeping cell suspected: zero traffic for 60 minutes", "NR cell setup failure", "Cell S1 link down",
    "cell 95% PRB used", "cell 12 UEs attached", "cell 30 dB margin", "cancelled 5 jobs", "excellent 7",
    "pci 0000:03:00.0: BAR 0 failed", "pci 0000:af:00.0 reset", "MRBTS-9876/LNBTS-9876 fault", "BTS-12 fault",
    "sleepingCell=true", "active_cell=3", "I/O error, dev sda, sector 82133", "PCI bus reset", "Interface Gi0/1 down",
])
def test_other_numbers_are_not_taken_as_cells(cfg, message):
    assert cell_of(message, cfg) == ""


def test_several_cells_keep_order(cfg):
    assert cell_of("handover from cell 1 to cell 2 failed", cfg) == "1,2"
    assert cell_of("handover from cell 2 to cell 1 failed", cfg) == "2,1"
    assert cell_of("cell 1 locked, cell 1 PCI=101", cfg) == "1"
    assert cell_of("source_cell=1 target_cell=2 failed", cfg) == "1,2"


def test_same_second_cells_survive_storage_and_platform_duplicate_check(cfg, tmp_path):
    line = "2026-01-05 08:00:00 ERROR [ran] host=TPE-A03-GNB01 Cell {} offline"
    result = analyze_texts({"a.log": "\n".join(line.format(n) for n in (1, 2, 3))}, cfg)
    events = result["events"]
    conn = store.connect(tmp_path / "lac.db")
    assert len(store.load_events(conn, store.save_run(conn, result))) == 3
    conn.close()
    rows, _ = bridge.build_rows(events, cfg)
    assert len({(r["site_id"], r["description"], r["timestamp"]) for r in rows}) == 3
    assert rows[0]["description"].startswith("Cell Offline | TPE-A03-GNB01 | cell ")


def test_events_saved_before_cell_support_can_be_exported(cfg):
    event = analyse(cfg, ["Cell 1 offline"])["events"][0]
    del event["cell_id"]
    assert bridge.build_rows([event], cfg)[0][0]["description"] == "Cell Offline | TPE-A03-GNB01 | x1"


def test_learned_signature_still_applies_to_every_cell(cfg):
    signature = fingerprint("radio link lost cell 1")
    local = {**copy.copy(cfg), "_learned": {signature: {"category": "cell", "mode": "enforce"}}}
    events = analyse(local, ["radio link lost cell 1", "radio link lost cell 2"])["events"]
    assert signature == "radio link lost cell #"
    assert [(e["signature"], e["category"], e["rule_id"]) for e in events] == [
        (signature, "cell", review.learned_id(signature))] * 2


def test_cell_is_visible_in_outputs(cfg):
    result = analyse(cfg, ["Cell 7 offline"])
    assert "TPE-A03-GNB01｜小區 7｜Cell Offline" in outputs.render_html(result)
    assert "小區 7 出現" in result["events"][0]["summary"]
    assert outputs.events_frame(result["events"])["cell_id"].tolist() == ["7"]
    sources = {"a.log": "2026-01-05 08:00:00 ERROR [ran] host=TPE-A03-GNB01 Cell 7 offline"}
    assert "| TPE-A03-GNB01 | 7 |  | Cell 7 offline |" in evidence.to_markdown(evidence.build(result, sources))


@pytest.mark.parametrize("key", ["cell_id_patterns", "unit_id_patterns"])
def test_rules_without_id_patterns_are_rejected(tmp_path, key):
    rules = yaml.safe_load(DEFAULT_RULES.read_text(encoding="utf-8"))
    del rules[key]
    path = tmp_path / "rules.yaml"
    path.write_text(yaml.safe_dump(rules, allow_unicode=True), encoding="utf-8")
    with pytest.raises(ValueError, match=key):
        load_rules(path)
