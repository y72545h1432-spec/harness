"""INSTALL.md follows parts.json, and every folder of the repository belongs to a part someone can download."""

from __future__ import annotations

import json
import shutil
from pathlib import Path

from harness.observability import install_guide

REPO = Path(__file__).resolve().parents[1]


def test_install_guide_is_up_to_date_and_covers_every_folder() -> None:
    assert install_guide.problems(REPO) == []
    assert not install_guide.stale(REPO), "run `python -X utf8 -m harness knowledge install-guide` and commit INSTALL.md"


def test_every_partial_part_downloads_its_folders_and_what_it_brings() -> None:
    text = install_guide.render(REPO)
    for part in install_guide.load(REPO)["parts"]:
        assert f'<a id="{part["id"]}"></a>' in text
        if part["needs"] != ["."]:
            folders = [*part["needs"], *(b["path"] for b in part["brings"])]
            assert "git sparse-checkout set " + " ".join(folders) in text


def _repo_copy(tmp_path: Path) -> Path:
    root = tmp_path / "repo"
    root.mkdir()
    shutil.copy2(REPO / "parts.json", root / "parts.json")
    for part in install_guide.load(REPO)["parts"]:
        for rel in [*part["needs"], *(b["path"] for b in part["brings"])]:
            if rel != ".":
                (root / rel).mkdir(parents=True, exist_ok=True)
    for name in install_guide.load(REPO)["whole_only"]:
        (root / name).mkdir(exist_ok=True)
    return root


def test_a_new_top_folder_must_belong_to_a_part(tmp_path: Path) -> None:
    root = _repo_copy(tmp_path)
    assert install_guide.problems(root) == []
    (root / "examples").mkdir()
    assert install_guide.problems(root) == [
        "`examples/` belongs to no part: add it to a part of parts.json, or to whole_only with the reason"
    ]
    (root / ".pytest_cache").mkdir()
    assert len(install_guide.problems(root)) == 1, "hidden caches are not work of the repository"


def test_a_part_that_names_a_missing_folder_is_refused(tmp_path: Path) -> None:
    root = _repo_copy(tmp_path)
    data = json.loads((root / "parts.json").read_text(encoding="utf-8"))
    data["parts"][1]["brings"].append({"path": "knowledge/moved-away", "why": "it was here"})
    (root / "parts.json").write_text(json.dumps(data), encoding="utf-8")
    assert install_guide.problems(root) == [
        f"{data['parts'][1]['id']}: `knowledge/moved-away` is not a folder of the repository"
    ]
