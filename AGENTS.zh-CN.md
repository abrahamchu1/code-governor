# AGENTS.md

[English](AGENTS.md) · **中文**

这个仓库里有一个治理器（`gov.py`）。你在改代码前后要用它，完整操作手册见 **[SKILL.md](SKILL.md)**——先读那个，这份只是最硬的部分。

## 三条不许破

1. **不许自己改判据。** `criteria.json`、`redlines.json`、`symptoms/thresholds.py` 是标准不是代码。改它们等于改尺子，而尺子该不该动是人的判断。
2. **不许自己宣布合格。** 可以说「check 现在 85 分，S1 是 65，原因是 X」，不能说「现在没问题了」。合格只有人能宣布。
3. **不许跳过登记改红线文件。** 顺序永远是：`gate` 查 → `claim` 登 → 改。

## 改之前

```bash
python gov.py status                                  # 这仓库现在什么样
python gov.py check . --json > /tmp/before.json       # 留个底，改完好比
python gov.py brief <要改的文件>                       # 撞了什么红线、会连累谁
python gov.py gate --action edit -p <要改的文件>       # 退出码 0 放行 / 1 拒绝
```

被拒就停下，告诉人「这个文件在红线内」，**别自己 claim 了继续**。

`brief` 是唯一在你动手**之前**把红线和影响面摆到眼前的命令；其余都是事后才说，
那时能选的只剩「撤」和「解释」。「绝对」是停，「提示」是知道了——两级不是一个东西的两档。

还没建图？每个工程建一次：`python gov.py map build -p .`
动过 import 关系之后要重建：地图是快照，不是实时视图。

## 改之后

```bash
python gov.py check . --json > /tmp/after.json
python gov.py check . --to-ticket      # 发现的问题落单，标「等复核」
```

分数掉了先分清是代码变差了还是判据变了——判据在 `criteria.json` 和 `symptoms/thresholds.py` 里，如果是别人改了阈值，你在代码里找不到任何对应的退化。

## 两个读输出的坑

- `score: null` 是「这条线对这个仓库不成立」，不是 0 分。小项目没有红线清单不是缺陷。看到 `—` 别去修。
- `evidence` 是坐标（`file.py:12`），先看那一行，别按 `summary` 猜。

## 发现了问题怎么办

出单，不自己决定修不修：

```bash
python gov.py ticket note -t "标题" -p <路径>
```

单标「等复核」，人点头才动。你可以在单上写建议和代价，但动手要等。
