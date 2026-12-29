"""FabPack 的离线回归，使用临时零件、工艺计划和最小工程元数据。"""
import json
from pathlib import Path
import zipfile

import pytest

from subskills.fabpack.scripts import bambu, production


def test_alternative_processes_count_once_and_detect_source_edits(tmp_path, capsys):
    """备选工艺可共用源件，改图后需要重新盘点。"""
    part = tmp_path / "P-01 下托环.SLDPRT"
    part.write_bytes(b"original")
    record = dict(source=part.name, config="默认", quantity=2, sha256=production.sha(part))
    plan = tmp_path / "plan.json"
    items = [dict(record, process="print", material="ABS"), dict(record, process="cnc", material="PVDF")]
    plan.write_text(json.dumps(dict(items=items)), encoding="utf-8")
    routes, sources, _ = production.load_plan(plan)
    assert set(routes) == {Path("03 3D打印件/ABS") / part.stem, Path("01 CNC加工/PVDF") / part.stem}
    assert len(sources) == 1
    assert "单台合计 2 件" in capsys.readouterr().out
    part.write_bytes(b"updated")
    with pytest.raises(ValueError, match="源零件发生变化"):
        production.load_plan(plan)


def test_stage_refuses_existing_folder(tmp_path):
    """组包时已有目录中的人工记录应受到保护。"""
    root = tmp_path / "样机生产"
    root.mkdir()
    with pytest.raises(ValueError, match="拒绝覆盖"):
        production.stage(root, tmp_path / "plan.json", None)


def test_custom_layer_height_survives_project_metadata_roundtrip(tmp_path):
    """只验证自定义层高及继承信息的写回，实际走线由切片器另验。"""
    base = tmp_path / "base.3mf"
    project = tmp_path / "project.3mf"
    process = tmp_path / "process.json"
    process.write_text(json.dumps({"layer_height": "0.1"}), encoding="utf-8")
    for path, height in [(base, "0.2"), (project, "0.1")]:
        cfg = dict(printer_model="test", nozzle_diameter=["0.4"], print_settings_id="0.20mm Standard",
                   layer_height=height, different_settings_to_system=[""], inherits_group=[""])
        with zipfile.ZipFile(path, "w") as archive:
            archive.writestr("Metadata/project_settings.config", json.dumps(cfg))
            archive.writestr("Metadata/model_settings.config", "<config/>")
    marked = bambu.mark_process(project, base, process, "ring")
    result = bambu.settings(marked)
    assert result["inherits_group"] == ["0.20mm Standard"]
    assert result["custom_values"] == {"layer_height": "0.1"}
    assert bambu.settings(project)["differences"] == []
