# FabPack

FabPack 将 SolidWorks 设计整理成按工艺、材料和零件分组的生产包。随 [SolidWorks Automation](../../README.md) 一起安装。支持按名称调用子技能的客户端可以直接使用 `$fabpack`。

> 用 $fabpack 根据当前总装更新生产包，保留核对表里的采购记录，并检查打印件的 3MF 参数。

| 工艺 | 每件交付文件 |
|---|---|
| CNC 加工 | PDF、STP |
| 下料 | DXF、PDF、STP |
| 3D 打印 | STP、STL、3MF |

每个零件沿用工程文件名。根目录存一份 `核对表.xlsx`。同一零件有两种备选工艺时，两种文件分别存放，单台用量计一次。

## 使用方式

- 原生盘点和 STEP 导出使用 Windows、SolidWorks、pywin32 和父技能的连接与导出脚本。外部引用件在完整的装配副本中处理。
- 出图与表格更新由对应工具完成。用 `production.py plan` 对照物料清单，`stage` 从已有制造文件生成候选目录，`check` 只读检查目录和基础格式。三个命令使用 Python 3.10 及以上版本的标准库。
- `bambu.py` 使用本机 Bambu Studio 对单件单盘试切和重开复切。交付前还需查看工程设置、修改体和实际走线。

从仓库根目录检查现有生产包时运行

```powershell
python -X utf8 -B subskills/fabpack/scripts/production.py check --root 'D:/工作/样机生产'
```

[技能入口](SKILL.md) · [工艺计划示例与命令](references/tools.md) · [制造与验收要求](references/manufacturing.md)
