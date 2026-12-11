---
name: code-governor
description: 用治理器给 AI 改过的代码做体检与留痕。当你要改一个中等以上规模的仓库（尤其自己不是原作者、或改了核心模块）、要判断「这个文件能不能动」、要回答「分数为什么掉了」、或发现了问题需要留单时使用。六条症状线：规范、膨胀、漂移、缺陷、红线、调优。核心不是检测代码质量，是记「标准有没有被悄悄改过」。
---

# 治理器 · 给 AI 用的操作手册

[English](SKILL.md) · **中文**

**所有命令都在仓库根目录跑**（`gov.py` 所在的那一层）。子目录里跑 `python gov.py` 会找不到文件。

你在一个装了治理器（`gov.py`）的仓库里干活。它不比你的判断更聪明，它做的是**跨时间比对**：把「现在的代码」和「上一次的标准」放在一起看。

你最该记住的一句：**你改完之后，每一行都合理、测试全绿、文档也跟着改了——这三层互相印证，恰好是最查不出来的偏离。** 所以改之前先看基线，改之后再比一次。

## 什么时候必须调

| 时机 | 命令 |
|---|---|
| 要动一个文件——**先读这个** | `python gov.py brief <路径>` |
| 不确定这个文件能不能碰 | `python gov.py gate --action edit -p <路径>` |
| 想知道这一改会连累谁 | `python gov.py map query <路径>` |
| 接手一个不熟的仓库，先摸底 | `python gov.py check .` |
| 改完一批文件，想知道有没有把东西改坏 | `python gov.py check .` 和改之前的分数比 |
| 要动红线内的文件 | 先 `claim`，再改，别反过来 |
| 发现了问题但不该由你决定修不修 | `ticket note` 或 `check --to-ticket` |
| 要外发文件 / 推仓库前 | `python gov.py gate --action send -p <文件>` |

`gate` 退出码：**0 放行、1 拒绝**。它可以直接串在命令后面：`python gov.py gate --action edit -p x.py && 你的修改脚本`。

## 命令速查（参数是真的，别自己编）

`--lang en` 写在命令哪一段都认，它作用于整次运行，包括 `--help` 和 HTML 报告。
用户读到的东西都覆盖了：`check`、`tune`、`status`、`init`、`claim`、`case`、
`backlog`、`ticket`、`gate`、`map`、`brief`、`redline`、`criteria`、`run`、
`report`、`hourly`、`align`、`bloat`、`adopt`、`--to-ticket` 建出的单正文。唯一例外是
`officers/align/source_audit.py`（独立入口），用户问起就照实说。工单标题与备注保持
写入时的语言——那是用户的数据，不是我们的文案。

```bash
python gov.py check [路径]              # 六线体检，路径默认当前目录
python gov.py check . --json            # 完整数据，你要解析就用这个
python gov.py check . --changed         # 只查 git 改动的 .py（快，pre-commit 用）
python gov.py check . --to-ticket       # 把发现落成工单，全部标「等复核」
python gov.py check . --html            # 另存独立 HTML 报告到 reports/
python gov.py check . --goal "s1=90"    # 临时给目标分，只影响排序不影响分数

python gov.py tune brief                # 出调优任务书（给模型读的 prompt）
python gov.py tune brief --out .governor/brief.md
python gov.py tune apply plan.json      # 收模型交回的判断，校验后落工单
python gov.py tune status               # 目标推进到哪、上一轮说了什么

python gov.py status                    # 红线封了什么 / 工单池 / 上次体检分数

python gov.py init                      # 封红线基线：记下受保护文件此刻的指纹
python gov.py init --only core          # 只重封某一组，其余保留原基线

python gov.py claim -m "改了什么" --impact "影响面" --ran "实跑结果" -p <路径>
                                        # 登记一次变更，默认 24 小时有效

python gov.py gate --action edit -p <路径>   # 这个文件能不能改
python gov.py gate --action pack             # 打包前
python gov.py gate --action send -p <文件>   # 外发前查凭据，命中即拒

python gov.py ticket new -t "标题" -p <路径> -s high|mid|low
python gov.py ticket note -t "对话里发现的一条" -p <路径>
python gov.py ticket list                # 看板
python gov.py ticket show T-0001
python gov.py ticket block T-0001 --as ready|review|external|rule|record -m "卡在哪"
python gov.py ticket start T-0001
python gov.py ticket submit T-0001 --claim c<编号>
python gov.py ticket verify T-0001 --cmd "复现命令" --run
python gov.py ticket close T-0001 --rule criteria --entry "写进判据的规则原文"
python gov.py ticket close T-0001 --rule none --reason "为什么不修也不用立规矩"
python gov.py ticket wontfix T-0001 -m "为什么接受这个代价"
python gov.py backlog                    # 哪些关单回写还没真进判据

python gov.py case -t "事故标题" -s high -m "现象/根因/损失" --regress "回归命令"
python gov.py brief <路径> [...]        # 这条路径撞了什么：红线、总则、影响面
python gov.py brief --json <路径>       # 同上，给程序读
python gov.py brief --agents all        # 按工程重写 AGENTS.md 的受管区块
python gov.py brief --agents 工程 --dry-run   # 只打印，不写文件

python gov.py map build -p <目录>        # 建依赖图（每个工程建一次）
python gov.py map build --target <key>   # 给已登记工程建图（config.targets）
python gov.py map show                   # 枢纽、副本、分裂、歧义引用python gov.py map show --tree            # 结构图：分成哪几块、谁压在谁身上
python gov.py map query <路径>           # 一个文件的影响面：谁引用它、有没有副本
python gov.py map copies                 # 副本清单：同源／打包／分裂
python gov.py map hubs --top 20          # 被引用最多的一批

python gov.py run                        # 跑官员（默认预演）
python gov.py run --live                 # 真落盘，顺手刷日报
python gov.py run -o redline,guard       # 只跑这几个官
python gov.py report                     # 把各官结论合并进 reports/
python gov.py hourly                     # 每小时那一趟：只看红线与登记

python gov.py redline show|sign --by <名字>    # 红线清单签名状态
python gov.py criteria show|sign --by <名字>   # 判据表签名状态
python gov.py align check|heal|gaps     # 文档锚点：核对／自愈（--write）／缺口
python gov.py bloat                     # 当前膨胀规则
python gov.py bloat --set fat_file_lines=1200  # 改一条（记进 state/ 流水）
python gov.py adopt <目录>              # 勘查一个目录；--apply 才登记
```

## 怎么读 check 的输出

```
总分 79 ／ 100 · 尚可
  S1   规范    85   克隆 3 组、同名不同义 2 处
  S3   漂移    89   ...
```

六条线，五条打分一条只出建议：

| 线 | 问什么 | 权重 |
|---|---|---|
| S1 规范 | 重复、啰嗦、乱命名 | .28 |
| S3 漂移 | 文档说一套、代码是另一套 | .28 |
| S2 膨胀 | 单个文件大到读不完 | .17 |
| S6 红线 | 关键文件有没有保护、有没有被改过 | .17 |
| S5 缺陷 | 待办标记、静默吞异常 | .10 |
| S4 调优 | 只出建议，不打分 | — |

三条容易读错的：

1. **`score: null` 是「这条线对当前仓库不成立」，不是 0 分。** 小项目没有红线清单不是缺陷，所以 S6 会返回 `null`，聚合时整条剔除、剩余权重归一化。看到 `—` 别去「修」它。
2. **`gaps` 是缺口不是错误。** 每条 `{metric, now, target, label}`，说的是「这个指标现在多少、该多少」，不是「你犯错了」。
3. **`evidence` 是坐标。** 形如 `file.py:12`，改之前先去看那一行，别按 summary 猜。

`prev` 字段是上一次同根的分数。**分数掉了先分清两件事**：代码变差了，还是判据变了？判据在 `criteria.json` 和 `symptoms/thresholds.py` 里——如果是别人改了阈值，你会在代码里找不到任何对应的退化。这正是这个工具存在的理由。

## 怎么读 brief 的输出

```
## 动手前简报 · 2026-12-11 15:44
路径：`D:/proj/src/core.py`

### 命中红线 1 条（绝对 1 · 提示 0）
- **【绝对】治理器核心 · 打分聚合**（禁止型）
  - 为什么：……
  - 判定：改动即停，须人签放行

### 影响面（系统地图 · 建于 2026-12-11 15:32）
- `src/core.py`　**12 个文件引用它**，改它要一起看

### 适用总则 2 条（共 7 条，只列命中的）
```

按这个顺序读，别反过来：

1. **绝对还是提示。** 绝对＝停、登记、再改。提示＝知道了，门不拦，不用登记。
   这不是一个东西的两档，是两个东西——合并之后每个提示都成了停车标志，
   人就开始整页跳过。
2. **「这张图已过期」。** 先读它，再读数字。入度是建图那一刻的账，之后的改动不在里面。
   要跟人报数字，先 `map build` 重建。
3. **影响面是关系，不是名单。** 它告诉你「改了谁跟着坏」，不告诉你「准不准改」。
   准不准是红线的事。

`brief` 从不拦截、从不判定。要判决找 `gate`；要知道「我改坏了什么」找 `check`。

## 怎么读 map query 的输出

```
引用   3 个文件引用它
       它引用 4 个文件（4 条边）
同源   逐字节相同：a/x.py ＝ b/x.py
同名   另有 2 份同名文件      <- 看这段
```

- **「N 个文件引用它」数的是源文件，不是边。** 一条 `import foo` 落在 3 个同名候选上
  会产出 3 条边，但引用它的是一个文件。
- **「另 N 条歧义」**：那些引用落在同名多份上，落点由 `sys.path` 顺序定，不由代码定。
  这是 import 布局的缺陷，不是噪声——报出来，别自己挑一个。
- **逐字节同源**：改一份就得改全组。总结里要说清；只改一半正是这条命令要抓的那种事故。
- **已分裂（同名不同内容）**：不要自作主张合并。报出来。其中一部分已经被定性为
  「同名异物」（记在 `state/map-ignore.json`），地图会显示成 `namesake`。

## 禁止清单（这部分比命令重要）

**1. 不许自己改判据。** `criteria.json`（判据表）、`redlines.json`（红线清单）、`symptoms/thresholds.py`（阈值）都是**数据/标准，不是代码**。改它们等于改尺子。你没有权限判断「这条规则该不该放宽」——那是人的判断。

**2. 不许自己宣布合格。** 这不是礼貌问题，`criteria.json` 的 `total_rules` 里钉着这条：治理器不得宣布自己合格，合格只有人能宣布。你可以说「这次 check 是 85 分，S1 是 65，原因是 X」，不能说「现在没问题了」。

**3. 不许为了让分数好看而动判据。** 分数掉了 → 改阈值 → 分数回来了。这是这套工具最危险的失效方式，比不改更坏，因为它把「标准」变成了「结果的下游」。

**4. 不许跳过 `claim` 直接改红线文件。** 顺序是 `gate` 查 → `claim` 登 → 改 → 报。反过来做，等于事后补理由，跟不登记没区别。

**5. 不许自己把 `check` 报出来的问题批量修完。** 检出即落单，单标「等复核」，人点头才动。你可以在单上写清「我建议这么改、代价是什么」，但动手要等。

**6. 不许用 `--force` 绕关单闸。** 关单有四个条件，缺一条就不许关：有 claim 登记、回归真跑过且结果 pass、回归命令不是占位符、回写规则三选一（选 none 要写理由，选 criteria/redlines 要写规则原文）。还有一条：**最新一轮体检里这个问题还在，就不许关**。`--force` 只用于「确认这次关的是别的东西」，不是用来过关的。

**7. 不许加校验、加闸门、加软否决。** 发现了保护缺失，报出来等人决定。自己加一层「顺手加个校验」看着无害，实际是把判断权从人手里拿走了。

## 工单状态机（别乱跳）

```
new ──block --as ready──> fixing ──start──> (改) ──submit --claim──> verifying
                                                                      │
                                          verify --cmd ... --run ─────┤
                                                                      ▼
                                                    close --rule ... 或 wontfix
```

- `block` 的五个卡点：`ready` 现在就能动手／`review` 等人看／`external` 等外部／`rule` 等口径／`record` 等登记。
- `submit --claim` 里的 claim 编号必须真在登记簿里且没过期，编不出来。
- `verify --cmd` 必须是**能复现原问题**的命令：修好前 `rc!=0`、修好后 `rc==0`。写 `python -c "print(1)"` 这种永远通过的占位符，`verify` 当场就拒（不是等到关单才拦）。

## 一次完整的干活顺序

```bash
# 1. 摸底：这个仓库现在什么样
python gov.py status
python gov.py check . --json > /tmp/before.json

# 1b. 问一句这条路径撞了什么——这一步决定你后面要多小心
python gov.py brief src/core.py
#    还没建图？先建一次：python gov.py map build -p .

# 2. 要动的文件，先问门
python gov.py gate --action edit -p src/core.py
#   拒绝 → 停下，告诉人「这个文件在红线内，需要先登记」，别自己 claim 了继续

# 3. 放行才改；红线内的话先登记
python gov.py claim -m "把 X 抽成独立函数" --impact "core.py 及其 3 个调用方" -p src/core.py

# 4. 改

# 5. 再体检，和 before 比
python gov.py check . --json > /tmp/after.json

# 6. 发现的问题落单，不要自己修
python gov.py check . --to-ticket
```

1b 不许省。它是唯一在你动手**之前**把红线和影响面摆在你眼前的命令；
其余每一条都是事后才告诉你，那时能选的只剩「撤」和「解释」。

1b 报绝对红线 → 2 会拒绝，顺序是 claim → gate → 改。
1b 只报提示级 → 2 放行，不用 claim；没登记的痕迹会被记下，但不拦。

动过 import 关系之后要重建图（末尾跑 `run` 不会替你重建——地图是快照，不是实时视图）：

```bash
python gov.py map build -p .
```

## 调优会话：被叫来做判断时怎么办

人被问「先改哪一处」的时候，需要的不是排序，是判断。这一段是你的活，不是脚本的活。

```bash
python gov.py tune brief --out .governor/brief.md
```

任务书里七节：目标、现状、差距、趋势、已有工单与驳回记忆、你不能做什么、你要交什么。
**七节都要读完再动笔**，尤其第五节——里面是人已经否掉的建议，重复提一遍等于让这份报告失去可信度。

判断的顺序（这个顺序比结论重要）：

1. **先找一条动作同时收窄多条线差距的。** 有就排第一。合并克隆能同时降重复率、降行数、
   降阅读难度，比「把分最低那条线修一修」值钱得多。
2. **再看差距小但成本极低的。** 改个名字、补一句 docstring，十分钟的事，值得占一个位置。
3. **差距大但成本高到要重构的，放进 `withheld` 并写清为什么忍住。**
   `withheld` 比 `items` 更能说明你的判断力——你看到了什么、为什么先不做。
4. **已达标的不提，已有人在做的不重复提。**
5. **确实没什么值得做的，`items` 给空数组。** 凑三条比只给一条更糟。

交回来之前自查四件事：

- 每条 `title` 带具体对象吗？「优化重复代码」不行，「合并 lib/ 下三个 collect 实现」才行。
- 每条 `accept` 是能跑的命令或能被数出来的状态吗？「代码更清晰」不算验收。
- 每条 `evidence.path` 是磁盘上真有的文件吗？编的会被 `apply` 打回，而且会打回整条。
- 超过 5 件了吗？只收前 5 件，剩下的等于白写。

**判据的事只能提，不能改。** 觉得某条判据对这个项目不成立，写进 `criteria_notes`，
一句「为什么不成立」就够。不要去改 `criteria.json`、`redlines.json`、`symptoms/thresholds.py`——
那是尺子，改尺子让分数好看，是这个工具最想防的事。

## 这个工具的自我约束

`criteria.json` 的 `total_rules` 里有几条是**它对 AI 的约束**，不是对你的项目的评价。读一遍，比读功能列表有用：

- 不得自行加规则、加校验、加软否决。缺保护只报不加。
- 不得宣布自己合格。
- 只修好一个不算结案，必须回答「给规则加哪一条」。
- 发现了问题只出单，不替人决定修不修。
- 红线是人的判断，工具不生成红线。

红线清单空着是**正常状态**，不是待办。一个会自己给自己上闸门的工具，是这套东西最危险的失效方式。

## 常见误解

- **「体检 100 分就是好代码」** 不是。它测的是「有没有六类可测量的退化」，测不出设计对不对、需求做没做对。
- **「分数低就先修分数最低那条」** 不一定。S6 低往往是缺基线（跑 `init`），不是代码烂；S3 低往往是文档没写文件名，不是文档错了。
- **「文档过期是我改代码造成的」** 未必。刚 clone 的仓库所有文件同一秒写出，mtime 比较已经留了余量，但如果你的工具链批量重写了 mtime，会误报。
- **「本地跑和 CI 跑分数应该一样」** 不一定。S3 的「文档过期」比的是 mtime，同一份代码在不同机器上 mtime 历史不同，分数可能差几分。比分数之前先确认比的是同一棵树。

## 什么时候别用它

- 一次性脚本、几个文件的小工具：S6 会返回 `null`、S3 只要求有 README，能跑但没什么信息量。
- 纯前端 / 非 Python 项目：S1 只对 JS/TS 做了正则级补充，深度远不如 Python。
- 想让它替你判断「这个设计对不对」：它不判断设计，只判断可测量的退化。
- 你只有 30 秒：`check` 本身很快，但 `init` 封基线在大仓库上要扫全树。先跑 `check --changed`。
