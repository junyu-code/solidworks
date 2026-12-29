"""只读盘点当前装配，或从隔离副本导出一个明确配置的 STEP。"""
import argparse
import hashlib
import json
from pathlib import Path
import shutil
import sys
import tempfile
import uuid

import pythoncom
import win32com.client as com
from win32com.client import VARIANT


# 从子技能定位仓库根目录，兼容不同的安装目录名。
PARENT_SCRIPTS = Path(__file__).resolve().parents[3] / "scripts"


def integer():
    return VARIANT(pythoncom.VT_BYREF | pythoncom.VT_I4, 0)


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def open_checked(sw, path, kind, config=""):
    err, warn = integer(), integer()
    # 装配只读打开；独立零件始终来自本轮临时副本。
    flags = 3 if kind == 2 else 1
    doc = sw.OpenDoc6(str(path), kind, flags, config, err, warn)
    if not doc or err.value or Path(get(doc, "GetPathName")) != path:
        raise RuntimeError(f"打开失败或同名文件冲突 {path}，错误 {err.value}")
    if warn.value:
        print(f"载入警告 {warn.value}，请复核 {path.name}", file=sys.stderr)
    return doc, warn.value


def clean(doc):
    if get(doc, "GetSaveFlag") or doc.SketchManager.ActiveSketch:
        raise RuntimeError(f"文档在编辑中 {get(doc, 'GetTitle')}")


def inventory(sw, source, config):
    before = snapshot(sw, strict=True)
    doc = sw.GetOpenDocumentByName(str(source))
    owned = doc is None
    warn = None
    if owned:
        doc, warn = open_checked(sw, source, 2, config)
    try:
        if Path(get(doc, "GetPathName")) != source:
            raise RuntimeError("打开的总装与输入路径不同")
        clean(doc)
        edit = get(doc, "GetEditTarget")
        if edit is None or Path(get(edit, "GetPathName")) != source:
            raise RuntimeError("总装正在编辑组件")
        active = doc.ConfigurationManager.ActiveConfiguration.Name
        if config and config != active:
            raise RuntimeError(f"当前配置为 {active}，与指定配置不同")
        parts, skipped, issues = {}, [], []
        for comp in doc.GetComponents(False) or ():
            name = comp.Name2
            if get(comp, "IsSuppressed"):
                skipped.append([name, "抑制"])
                continue
            if get(comp, "ExcludeFromBOM"):
                skipped.append([name, "排除出 BOM，复核用途"])
                continue
            path = Path(get(comp, "GetPathName") or "")
            model = get(comp, "GetModelDoc2")
            if not model or not path.is_file() or not path.is_absolute() or get(comp, "IsVirtual"):
                issues.append([name, "虚拟、轻化、缺失或路径未解析"])
                continue
            if Path(get(model, "GetPathName")) != path or get(model, "GetSaveFlag"):
                issues.append([name, "加载路径不符或存在未保存改动"])
                continue
            if path.suffix.lower() == ".sldasm":
                continue
            cfg = comp.ReferencedConfiguration
            if not cfg or path.suffix.lower() != ".sldprt":
                issues.append([name, "核对引用配置和文件类型"])
                continue
            key = (path, cfg)
            if key not in parts:
                parts[key] = dict(source=str(path), config=cfg, quantity=0, sha256=digest(path))
            parts[key]["quantity"] += 1
        return dict(assembly=str(source), config=active, load_warning=warn,
                    parts=list(parts.values()), skipped=skipped, issues=issues)
    finally:
        if owned and not close(sw, doc, before, verified=True):
            print("本次打开的装配窗口需复核", file=sys.stderr)


def step(sw, source, config, target):
    # 不切换用户当前零件配置，带上下文引用的零件另走完整装配副本。
    loaded = sw.GetOpenDocumentByName(str(source))
    if loaded:
        clean(loaded)
    if sw.GetDocumentDependencies2(str(source), True, False, False):
        raise ValueError("该件有外部依赖，请在引用隔离的装配副本中导出")
    before = snapshot(sw, strict=True)
    previous = sw.ActiveDoc
    old_title = get(previous, "GetTitle") if previous else ""
    folder = Path(tempfile.mkdtemp(prefix="sw-export-"))
    copy = folder / ("part_" + uuid.uuid4().hex + ".SLDPRT")
    original = digest(source)
    shutil.copyfile(source, copy)
    doc, warning = open_checked(sw, copy, 1, config)
    try:
        if warning or get(doc.Extension, "ListExternalFileReferencesCount"):
            raise RuntimeError("零件载入有警告或残留外部引用，请复核")
        if doc.ConfigurationManager.ActiveConfiguration.Name != config:
            raise ValueError("指定的制造配置未生效")
        if Path(get(sw.ActiveDoc, "GetPathName")) != copy or not doc.ForceRebuild3(False):
            raise RuntimeError("副本未激活或无法重建")
        bodies = doc.GetBodies2(0, False) or ()
        if not bodies:
            raise ValueError("没有可导出的实体")
        volume = sum(b.GetMassProperties(1.0)[3] for b in bodies) * 1e9
        # 只在临时文件内保存重建结果，确认状态后再导出。
        if get(doc, "GetSaveFlag"):
            err, warn = integer(), integer()
            if not doc.Save3(1, err, warn) or err.value or warn.value:
                raise RuntimeError(f"临时副本保存异常 {err.value}/{warn.value}")
        temp_step = folder / "part.stp"
        if not export_step(doc, str(temp_step)):
            raise RuntimeError("STEP 导出失败")
        data = temp_step.read_bytes()
        if b"ISO-10303-21;" not in data[:100] or b"END-ISO-10303-21;" not in data[-1024:]:
            raise RuntimeError("STEP 文件不完整")
        if digest(source) != original or doc.ConfigurationManager.ActiveConfiguration.Name != config:
            raise RuntimeError("导出期间源文件或配置发生变化")
        with target.open("xb") as handle:
            handle.write(data)
        print(json.dumps(dict(source=str(source), config=config, bodies=len(bodies),
                              volume_mm3=volume, sha256=original), ensure_ascii=False))
    finally:
        if close(sw, doc, before, verified=True):
            for p in (copy, folder / "part.stp"):
                p.unlink(missing_ok=True)
            if not any(folder.iterdir()):
                folder.rmdir()
        else:
            print(f"请复核临时窗口 {copy}", file=sys.stderr)
        if old_title and (not sw.ActiveDoc or get(sw.ActiveDoc, "GetTitle") != old_title):
            sw.ActivateDoc3(old_title, False, 2, integer())


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["bom", "step"])
    parser.add_argument("source", type=Path)
    parser.add_argument("--config", default="")
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--prog-id", default="SldWorks.Application")
    parser.add_argument("--sw-scripts", type=Path, default=PARENT_SCRIPTS,
                        help="父技能的 scripts 目录，默认从当前仓库定位")
    args = parser.parse_args()
    src = args.source.resolve(strict=True)
    out = args.out.resolve()
    is_step = args.action == "step"
    if src.suffix.lower() != (".sldprt" if is_step else ".sldasm"):
        parser.error("bom 接受 SLDASM，step 接受 SLDPRT")
    if out.exists() or out.suffix.lower() != (".stp" if is_step else ".json"):
        parser.error("使用空闲的工作区路径，bom 输出 .json，step 输出 .stp")
    if is_step and not args.config:
        parser.error("导出零件需给出明确的 --config")
    sys.path.insert(0, str(args.sw_scripts.resolve(strict=True)))
    global get, close, snapshot, export_step
    from sw_connect import get_com_member as get, close_work_window as close, snapshot_open_documents as snapshot
    from sw_export import export_to_step as export_step

    out.parent.mkdir(parents=True, exist_ok=True)
    sw = com.GetActiveObject(args.prog_id)
    if is_step:
        step(sw, src, args.config, out)
    else:
        report = inventory(sw, src, args.config)
        with out.open("x", encoding="utf-8") as handle:
            json.dump(report, handle, indent=2, ensure_ascii=False)
        print(f"零件配置 {len(report['parts'])}，跳过 {len(report['skipped'])}，待核 {len(report['issues'])}")
        if report["issues"] or report["load_warning"] or not report["parts"]:
            return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
