# 运行脚本

从本技能目录使用 PowerShell，工作路径换成本轮独立的临时目录。Python 3.10+，用 `-X utf8 -B` 处理中文和缓存。以下文件都在工作区内，只有通过复核的交付件进入生产包。

## SolidWorks 盘点和 STEP

从 `subskills/fabpack` 运行父技能自检。使用带 pywin32 的 Python，连接已经运行的对应版本 SolidWorks，默认 ProgID 为 `SldWorks.Application`。需要指定版本时，按实际注册值传 `--prog-id`。默认使用仓库内的 [父技能脚本](../../../scripts/)，特殊安装布局可用 `--sw-scripts` 指定目录。

```powershell
python -X utf8 -B ../../scripts/sw_preflight.py
python -X utf8 -B scripts/sw_source.py bom 'D:/项目/总装.SLDASM' --out 'D:/工作/bom.json'
python -X utf8 -B scripts/sw_source.py step 'D:/项目/P-01 压板.SLDPRT' --config '加工底孔' --out 'D:/工作/压板.stp'
```

- `bom` 读取所选配置全层级的零件，按路径和引用配置汇总。结合装配树核对子装配 BOM 选项、排除项、镜像、阵列及标准件。轻化、丢失、虚拟组件、未保存改动和打开警告均需处理。已打开总装的 `load_warning=null` 表示这次没有重新载入。总装实例计数与供应商包装数量分开。
- `step` 适用于已保存、无外部依赖的单件，从临时副本按明确配置导出，打印源指纹和实体体积。源件有外部引用、联动方程或派生关系时，在引用完整的隔离副本中用 `sw_export.export_to_step`。单独调用脚本不负责生成 PDF 或确定制造参数。
- 装配引用配置与制造配置可以不同。计划中的 `config` 只对应 BOM，`--config` 用于 STEP 时传已核实的制造配置，在工作记录另列差异及证据。

## 计划与组包

每个工艺写一行。路径相对计划文件或用绝对路径。下面是字段示例，按项目替换。

```json
{
  "workbook": "核对表.xlsx",
  "items": [
    {
      "source": "D:/项目/P-01 压板.SLDPRT",
      "config": "默认",
      "quantity": 1,
      "process": "cnc",
      "material": "紫铜",
      "files": {"stp": "压板.stp", "pdf": "压板.pdf"}
    }
  ]
}
```

工艺值 `cnc`、`cut`、`print` 对应入口中的三类文件，`files` 键为小写扩展名，不含点。原始 .step 可以作为 stp 的来源。预览和检查时 `files`、`workbook` 可省略。整机使用 `--bom` 验证每个计划项对应的路径、引用配置、单台量和指纹。单件按需省略。计划行可附带源件 `sha256`，用于核对制图后模型是否变化。脚本列出 BOM 中未进入计划的配置，逐个确认标准件、参考件或制造漏项。

```powershell
python -X utf8 -B scripts/production.py plan --plan 'D:/工作/plan.json' --bom 'D:/工作/bom.json'
python -X utf8 -B scripts/production.py stage --plan 'D:/工作/plan.json' --bom 'D:/工作/bom.json' --root 'D:/工作/样机生产'
python -X utf8 -B scripts/production.py check --root 'D:/工作/样机生产' --plan 'D:/工作/plan.json'
```

`stage` 从已生成的文件组包，输出路径须全新。它对比来源与副本指纹，不覆盖用户目录。失败时保留待核现场，下一次用新目录。`check` 可单独检查现有整包，带计划时按完整包精确比较目录。局部更新时用完整计划，或省略计划再单独比对受影响项。对现有额外文件报告差异，禁止按差异自动清空。非拓竹、多盘、非标准交付布局按用户要求单独验证。

## 拓竹单件单盘

选择本机安装的 Bambu Studio 和与目标机型匹配的配置。切片器的命令行选项以本机帮助为准。已有项目复切和新建项目分别调用。

```powershell
python -X utf8 -B scripts/bambu.py 'D:/工作/框架.3mf' --cli 'D:/Bambu Studio/bambu-studio.exe' --work 'D:/工作/复切框架'
python -X utf8 -B scripts/bambu.py 'D:/工作/框架.stl' --cli 'D:/Bambu Studio/bambu-studio.exe' --work 'D:/工作/试切框架' --machine 'D:/工作/machine.json' --process 'D:/工作/process.json' --filament 'D:/工作/filament.json' --bed 'Engineering Plate' --base 'D:/工作/标准工艺.3mf'
```

- 新建用完整有效的机型、工艺和材料配置，保留既定打印方向。已在热床坐标摆好的大件加 `--placed`，否则自动排版。自定义工艺用同机型、同喷嘴、同标准预设的原始工程作 `--base`，对比工艺项写回差异和继承。核对基准确实未经修改。脚本仅补工艺差异，机器和耗材自定义项单独复核。
- 在 `check.json` 看首次与复切记录，核实预设名称、继承关系、自定义工艺值和原始目标。预设名称中的层高与实际切片值不一致时，脚本会提示复核。候选为首次目录的 `custom.3mf` 或 `project.3mf`，需要可编辑的无切片工程时用切片软件另存工程并再复切。涉及修改体的几何位置、支撑绘制、选择的耗材和实际走线均须另验。
- 试切脚本检查单盘、基础设定、重开差异及切片警告。CLI 成功后仍须检查工程打开时的显示层高、自定义项和物体级覆盖；未做界面核验要说明。切片时间、克重都是预估。只生成文件时不向打印机发任务。
