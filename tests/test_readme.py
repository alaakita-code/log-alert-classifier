import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
README = (ROOT / "README.md").read_text(encoding="utf-8")


def test_mermaid_edge_labels_are_quoted():
    """虛線標籤若寫成 -. 文字 .->，文字內的句點會造成 GitHub 無法繪製，一律使用 -.->|"文字"|。"""
    diagrams = re.findall(r"```mermaid\n(.*?)```", README, re.S)
    assert diagrams
    for diagram in diagrams:
        assert not re.search(r"-\.\s+\S.*\.->", diagram)
        assert all(label.startswith('"') and label.endswith('"') for label in re.findall(r"->\|(.*?)\|", diagram))


def test_readme_images_exist():
    paths = re.findall(r'(?:\]\(|src=")(docs/[^)"]+)', README)
    assert paths and all((ROOT / path).is_file() for path in paths)
