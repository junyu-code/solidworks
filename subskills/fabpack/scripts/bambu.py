"""从 STL 和本机配置创建拓竹工程，或复切已有工程。所有输出进入新的试切目录。"""
import argparse
import json
from pathlib import Path
import re
import shutil
import subprocess
import sys
from xml.etree import ElementTree as ET
import zipfile

CHECK = ("printer_model", "nozzle_diameter", "curr_bed_type", "layer_height",
         "print_settings_id", "inherits_group", "outer_wall_line_width", "inner_wall_line_width",
         "top_surface_line_width", "top_one_wall_type", "brim_object_gap",
         "initial_layer_print_height", "wall_loops", "wall_generator", "top_shell_layers",
         "bottom_shell_layers", "sparse_infill_density", "sparse_infill_pattern",
         "enable_support", "brim_type", "brim_width", "top_surface_speed", "outer_wall_speed",
         "ironing_type", "ironing_flow", "ironing_spacing", "ironing_speed")


def mark_process(path, base, process, label):
    """按同机型标准工程比对工艺，保存拓竹重开时要保留的自定义项。"""
    key = "Metadata/project_settings.config"
    with zipfile.ZipFile(base) as z:
        reference = json.loads(z.read(key))
    with zipfile.ZipFile(path) as z:
        cfg = json.loads(z.read(key))
    for field in ("printer_model", "nozzle_diameter", "print_settings_id"):
        if reference[field] != cfg[field]:
            raise ValueError(f"基准项目与新工程不匹配 {field}")
    if any(reference.get("different_settings_to_system", [""])[:1]):
        raise ValueError("请使用未修改工艺的同机型基准工程")
    keys = set(json.loads(process.read_text(encoding="utf-8-sig")))
    keys.update(["top_one_wall_type", "raft_first_layer_expansion", "skirt_loops"])
    keys.difference_update(["print_settings_id", "compatible_printers_condition", "name", "type", "from",
                            "inherits", "setting_id", "description", "version", "instantiation"])
    changed = {k for k in keys if k in cfg and cfg[k] != reference.get(k)}
    if not changed:
        return path
    diff = cfg["different_settings_to_system"]
    changed.update(filter(None, diff[0].split(";")))
    diff[0] = ";".join(sorted(changed))
    cfg["inherits_group"][0] = cfg["print_settings_id"]
    cfg["print_settings_id"] = f"{cfg['layer_height']}mm {label} @ {cfg['printer_model']}"
    marked = path.with_name("custom.3mf")
    with zipfile.ZipFile(path) as src, zipfile.ZipFile(marked, "x") as dst:
        for item in src.infolist():
            data = src.read(item)
            if item.filename == key:
                data = json.dumps(cfg, ensure_ascii=False, indent=2).encode("utf-8")
            dst.writestr(item, data)
    return marked


def settings(path):
    with zipfile.ZipFile(path) as z:
        cfg = json.loads(z.read("Metadata/project_settings.config"))
        model = ET.fromstring(z.read("Metadata/model_settings.config"))
        modifiers = []
        for p in model.findall(".//part[@subtype='modifier_part']"):
            options = {kv.get("key"): kv.get("value") for kv in p.findall("metadata")}
            # 保存后修改体的内部编号及原始来源矩阵可能变动，位置另查模型变换。
            modifiers.append({k: v for k, v in options.items()
                              if k not in ("name", "matrix") and not k.startswith("source_")})
        result = {k: cfg.get(k) for k in CHECK}
        result["modifiers"] = modifiers
        diff = (cfg.get("different_settings_to_system") or [""])[0]
        result["differences"] = sorted(filter(None, diff.split(";")))
        result["custom_values"] = {k: cfg.get(k) for k in result["differences"]}
        return result


def slice_once(cli, source, folder, args):
    folder.mkdir()
    local = "source" + source.suffix.lower()
    shutil.copyfile(source, folder / local)
    cmd = [str(cli), "--debug", "2", "--orient", "0", "--arrange", "0"]
    if local.endswith(".stl"):
        # 仅新建工程时允许自动排版，保留已定打印方向。
        cmd[-1] = "0" if args.placed else "1"
        for title in ("machine", "process", "filament"):
            shutil.copyfile(getattr(args, title), folder / (title + ".json"))
        cmd += ["--curr-bed-type", args.bed, "--load-settings", "machine.json;process.json",
                "--load-filaments", "filament.json"]
    cmd += ["--slice", "0", "--export-3mf", "project.3mf", local]
    with (folder / "slice.log").open("wb") as log:
        run = subprocess.run(cmd, cwd=folder, stdout=log, stderr=subprocess.STDOUT,
                             timeout=args.timeout, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    if run.returncode or not (folder / "result.json").is_file():
        raise ValueError(f"切片器返回 {run.returncode}，查看 {folder / 'slice.log'}")
    report = json.loads((folder / "result.json").read_text(encoding="utf-8-sig"))
    if report["return_code"] or len(report["sliced_plates"]) != 1:
        raise ValueError(f"该工具按单件单盘复核，请检查 {folder / 'result.json'}")
    plate = report["sliced_plates"][0]
    output = folder / "project.3mf"
    result = settings(output)
    with zipfile.ZipFile(output) as z:
        if z.testzip() or not z.getinfo("Metadata/plate_1.gcode").file_size:
            raise ValueError("项目损坏或没有有效切片")
        cfg = json.loads(z.read("Metadata/project_settings.config"))
        board = json.loads(z.read("Metadata/plate_1.json"))
        slots = board.get("filament_ids") or []
        result["materials"] = [cfg["filament_type"][i] for i in slots]
        result["bbox"] = board["bbox_all"]
    result["grams"] = round(sum(float(i["total_used_g"]) for i in plate["filaments"]), 2)
    result["minutes"] = round(plate["total_predication"] / 60, 1)
    result["warning"] = plate.get("warning_message")
    result["features"] = list(plate.get("feature_type_times", {}))
    if result["warning"] or result["grams"] <= 0 or not slots:
        raise ValueError(f"切片结果待复核 {folder / 'result.json'}，{result['warning']}")
    if abs(report["layer_height"] - float(result["layer_height"])) > 1e-5:
        raise ValueError("工程与切片的实际层高不一致")
    if report["wall_loops"] != int(result["wall_loops"]):
        raise ValueError("工程与切片的墙数不一致")
    return output, result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("--cli", type=Path, required=True)
    parser.add_argument("--work", type=Path, required=True)
    parser.add_argument("--machine", type=Path)
    parser.add_argument("--process", type=Path)
    parser.add_argument("--filament", type=Path)
    parser.add_argument("--bed")
    parser.add_argument("--base", type=Path, help="同机型、同喷嘴、同预设下未改工艺的标准 3MF")
    parser.add_argument("--placed", action="store_true", help="STL 已按机床坐标放置")
    parser.add_argument("--timeout", type=int, default=600)
    args = parser.parse_args()
    source = args.source.resolve(strict=True)
    cli = args.cli.resolve(strict=True)
    work = args.work.resolve()
    profiles = (args.machine, args.process, args.filament, args.bed)
    if source.suffix.lower() == ".stl":
        if not all(profiles):
            parser.error("新建项目需给出 --machine --process --filament --bed")
    elif source.suffix.lower() != ".3mf" or any(profiles) or args.placed or args.base:
        parser.error("复切只接受原始 3MF 和切片器路径、工作目录、超时")
    work.mkdir(parents=True, exist_ok=False)
    first, info = slice_once(cli, source, work / "first", args)
    if args.base:
        first = mark_process(first, args.base, args.process, source.stem)
        info.update(settings(first))
    _, again = slice_once(cli, first, work / "reopen", args)
    expected = settings(source) if source.suffix.lower() == ".3mf" else settings(first)
    changed = [k for k, v in expected.items() if v != info[k] or v != again[k]]
    if len(info["bbox"]) != 4 or len(again["bbox"]) != 4 or any(
            abs(a - b) > 0.001 for a, b in zip(info["bbox"], again["bbox"])):
        changed.append("bbox")
    if not any(info["differences"]):
        print("工艺差异表为空。采用自定义工艺时请提供 --base，或在界面另存并重开确认。")
    # 标准预设名称可能沿用原层高，避免把名称误读成当前切片值。
    label = re.match(r"^(\d+(?:\.\d+)?)\s*mm\b", info["print_settings_id"] or "", re.I)
    if label and abs(float(label[1]) - float(info["layer_height"])) > 1e-5:
        print(f"预设名称为 {info['print_settings_id']}，本次切片层高为 {info['layer_height']} mm，请复核界面显示。")
    for k in ("materials", "features"):
        if info[k] != again[k]:
            changed.append(k)
    evidence = dict(initial=info, reopen=again, changed=changed)
    (work / "check.json").write_text(json.dumps(evidence, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(info, ensure_ascii=False))
    if changed:
        raise ValueError(f"复切有差异 {changed}，见 {work / 'check.json'}")
    print(f"试切和复切一致，候选项目 {first}。仍需核对摆向、模型、耗材、局部走线和目标参数。")


if __name__ == "__main__":
    try:
        main()
    except (ValueError, KeyError, IndexError, OSError, zipfile.BadZipFile, subprocess.TimeoutExpired) as error:
        print(f"试切待核对 {error}", file=sys.stderr)
        sys.exit(2)
