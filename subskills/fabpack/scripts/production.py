"""按工艺计划生成一个新的待验收生产目录，或只读检查已有生产目录。"""
import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path
import re
import shutil
import sys
import zipfile

ROUTES = {
    "cnc": ("01 CNC加工", ("pdf", "stp")),
    "cut": ("02 下料", ("dxf", "pdf", "stp")),
    "print": ("03 3D打印件", ("stp", "stl", "3mf")),
}
FORMATS = {group: set(exts) for group, exts in ROUTES.values()}
BOOK = "核对表.xlsx"


def sha(path):
    with path.open("rb") as f:
        digest = hashlib.sha256()
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def read(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def safe(text):
    if (not isinstance(text, str) or not text or text != text.strip() or text.endswith(".")
            or re.search(r'[<>:"/\\|?*\x00-\x1f]', text)
            or re.fullmatch(r"(?i)(con|prn|aux|nul|com[1-9]|lpt[1-9])", text.split(".")[0])):
        raise ValueError(f"非法目录名 {text!r}")
    return text


def file_at(base, name):
    if not isinstance(name, str):
        raise ValueError("文件路径须为字符串")
    path = (base / name).resolve(strict=True)
    if not path.is_file() or not path.stat().st_size:
        raise ValueError(f"找不到有效文件 {path}")
    return path


def file_check(path, material=None):
    if not path.is_file() or not path.stat().st_size:
        raise ValueError("空文件")
    ext = path.suffix.lower()
    with path.open("rb") as f:
        header = f.read(2048)
        f.seek(max(path.stat().st_size - 2048, 0))
        tail = f.read()
    if ext == ".stp" and (b"ISO-10303-21;" not in header or b"END-ISO-10303-21;" not in tail):
        raise ValueError("STEP 头尾不完整")
    if ext == ".pdf" and (not header.startswith(b"%PDF-") or b"%%EOF" not in tail):
        raise ValueError("PDF 头尾不完整")
    if ext == ".dxf" and not header.startswith(b"AutoCAD Binary DXF"):
        if b"SECTION" not in header or b"EOF" not in tail:
            raise ValueError("DXF 结构异常")
    if ext == ".stl":
        count = int.from_bytes(header[80:84], "little")
        if not (count and path.stat().st_size == 84 + 50 * count):
            if not (header.lstrip().startswith(b"solid") and b"facet" in header and b"endsolid" in tail):
                raise ValueError("STL 长度或面片信息异常")
    if ext not in (".3mf", ".xlsx"):
        return
    with zipfile.ZipFile(path) as z:
        if z.testzip() or len(z.namelist()) != len(set(z.namelist())):
            raise ValueError("压缩包损坏或有同名成员")
        if ext == ".xlsx":
            z.getinfo("xl/workbook.xml")
            if not any(k.startswith("xl/worksheets/sheet") for k in z.namelist()):
                raise ValueError("工作表缺失")
            return
        z.getinfo("3D/3dmodel.model")
        z.getinfo("Metadata/model_settings.config")
        cfg = json.loads(z.read("Metadata/project_settings.config"))
        if float(cfg["layer_height"]) <= 0 or int(cfg["wall_loops"]) < 1:
            raise ValueError("层高或墙数无效")
        materials = cfg["filament_type"]
        plate = json.loads(z.read("Metadata/plate_1.json"))
        slots = plate.get("filament_ids") or []
        used = [materials[i] for i in slots] if slots else materials
        if material and material.casefold() not in {str(s).casefold() for s in used}:
            raise ValueError(f"项目中未找到目录材料 {material}，请核查耗材映射")
        print(f"  {path.stem} | {cfg['printer_model']} | {cfg['curr_bed_type']} | "
              f"{cfg['layer_height']} mm | {cfg['wall_loops']} 墙 | {cfg['sparse_infill_density']}")


def load_plan(plan, bom=None):
    obj = read(plan)
    index = {}
    if bom:
        report = read(bom)
        if report.get("issues") or report.get("load_warning"):
            raise ValueError("BOM 存在未解析项或加载警告，请先核对")
        index = {(Path(p["source"]).resolve(), p["config"]): p for p in report["parts"]}
    routes, parts, stamps = {}, {}, {}
    for row in obj["items"]:
        part = file_at(plan.parent, row["source"])
        if part.suffix.lower() != ".sldprt":
            raise ValueError(f"计划源需为零件 {part}")
        config = row["config"]
        qty = row["quantity"]
        if not isinstance(config, str) or not config.strip() or type(qty) is not int or qty < 1:
            raise ValueError(f"请确认配置和单台量 {part.name}")
        ident = (part, config)
        if part not in stamps:
            stamps[part] = sha(part)
        if "sha256" in row and row["sha256"] != stamps[part]:
            raise ValueError(f"计划生成后源零件发生变化 {part.name}")
        if bom:
            record = index.get(ident)
            if not record or record["quantity"] != qty or record["sha256"] != stamps[part]:
                raise ValueError(f"与总装盘点的引用配置、数量或源指纹不符 {part.name}")
        if ident in parts and parts[ident] != qty:
            raise ValueError(f"同一零件多工艺的单台数量冲突 {part.name}")
        parts[ident] = qty
        group, exts = ROUTES[row["process"]]
        name = safe(part.stem)
        folder = Path(group) / safe(row["material"]) / name
        if any(str(k).casefold() == str(folder).casefold() for k in routes):
            raise ValueError(f"多个配置或来源写入同一目录 {folder}")
        routes[folder] = (row, exts)
    if not parts:
        raise ValueError("计划中没有制造件")
    print(f"计划共 {len(parts)} 种零件配置、{len(routes)} 个工艺目录，单台合计 {sum(parts.values())} 件")
    remaining = index.keys() - parts.keys()
    if remaining:
        print(f"BOM 中另有 {len(remaining)} 种配置未列入制造计划，请核对外购、参考件或漏项")
        for path, config in sorted(remaining):
            print(f"  {path.name} | {config} | {index[path, config]['quantity']} 件")
    return routes, stamps, obj.get("workbook")


def inspect(root, expected=None):
    if not root.is_dir():
        raise ValueError(f"找不到生产目录 {root}")
    errors, actual = [], set()
    if root.is_symlink() or root.absolute() != root.resolve():
        raise ValueError("请使用生产目录的实际路径")
    if not (root / BOOK).is_file():
        errors.append(f"缺少 {BOOK}")
    for path in root.rglob("*"):
        rel = path.relative_to(root)
        bits = rel.parts
        if path.is_symlink() or path.resolve() != path.absolute():
            errors.append(f"目录中有链接，需确认归属 {rel}")
            continue
        try:
            if rel == Path(BOOK):
                file_check(path)
                continue
            if bits[0] not in FORMATS:
                raise ValueError("非标准根目录项")
            if path.is_dir():
                if len(bits) > 3 or not any(path.iterdir()):
                    raise ValueError("目录层级异常或为空")
                if len(bits) == 3:
                    actual.add(rel)
                    found = {p.name for p in path.iterdir()}
                    wanted = {path.name + "." + ext for ext in FORMATS[bits[0]]}
                    if found != wanted:
                        raise ValueError(f"缺少 {sorted(wanted-found)}，多出 {sorted(found-wanted)}")
            else:
                if len(bits) != 4:
                    raise ValueError("文件目录层级错误")
                file_check(path, bits[1])
        except (ValueError, OSError, KeyError, IndexError, TypeError, zipfile.BadZipFile) as e:
            errors.append(f"{rel} | {e}")
    if not actual:
        errors.append("没有制造件目录")
    if expected is not None:
        errors.extend(f"计划目录缺失 {p}" for p in sorted(set(expected) - actual))
        errors.extend(f"计划外目录 {p}" for p in sorted(actual - set(expected)))
    print("目录数", dict(Counter(p.parts[0] for p in actual)))
    if errors:
        raise ValueError("\n".join(errors))
    print("目录、同名文件套数和基础格式检查通过。几何、图纸、切片和表内数据另行核验。")


def stage(root, plan, bom):
    if root.exists() or root.is_symlink():
        raise ValueError("仅在新目录内组包，拒绝覆盖现有生产目录")
    inputs = {path: sha(path) for path in (plan, bom) if path}
    routes, originals, book = load_plan(plan, bom)
    originals.update(inputs)
    jobs = {Path(BOOK): file_at(plan.parent, book)}
    for folder, (row, exts) in routes.items():
        if set(row["files"]) != set(exts):
            raise ValueError(f"{folder} 需要 {exts}")
        for ext in exts:
            src = file_at(plan.parent, row["files"][ext])
            if src.suffix.lower() not in ({".step", ".stp"} if ext == "stp" else {"." + ext}):
                raise ValueError(f"源格式错误 {src}")
            jobs[folder / (folder.name + "." + ext)] = src
    if jobs[Path(BOOK)].suffix.lower() != ".xlsx":
        raise ValueError("核对表应为 XLSX 文件")
    originals.update({p: sha(p) for p in set(jobs.values())})
    root.mkdir(parents=True)
    for rel, src in jobs.items():
        out = root / rel
        out.parent.mkdir(exist_ok=True, parents=True)
        with src.open("rb") as fin, out.open("xb") as fout:
            shutil.copyfileobj(fin, fout)
        if sha(out) != originals[src]:
            raise ValueError(f"文件复制异常 {rel}")
    inspect(root, routes)
    for path, old in originals.items():
        if sha(path) != old:
            raise ValueError(f"组包期间来源变化，需重做 {path}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["plan", "stage", "check"])
    parser.add_argument("--plan", type=Path)
    parser.add_argument("--root", type=Path)
    parser.add_argument("--bom", type=Path)
    args = parser.parse_args()
    if (args.action != "check" or args.bom) and not args.plan:
        parser.error("需要 --plan")
    if args.action != "plan" and not args.root:
        parser.error("需要 --root")
    if args.action == "stage":
        stage(args.root, args.plan, args.bom)
    elif args.action == "plan":
        routes = load_plan(args.plan, args.bom)[0]
        for path, (_, exts) in routes.items():
            print(path, ", ".join(exts))
    else:
        routes = load_plan(args.plan, args.bom)[0] if args.plan else None
        inspect(args.root, routes)


if __name__ == "__main__":
    try:
        main()
    except (ValueError, OSError, KeyError, TypeError) as error:
        print(f"待核对 {error}", file=sys.stderr)
        sys.exit(2)
