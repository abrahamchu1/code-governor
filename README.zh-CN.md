# 治理器 · code-governor

[![体检](https://github.com/abrahamchu1/code-governor/actions/workflows/check.yml/badge.svg)](https://github.com/abrahamchu1/code-governor/actions/workflows/check.yml)
[![MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)
[![release](https://img.shields.io/github/v/release/abrahamchu1/code-governor)](https://github.com/abrahamchu1/code-governor/releases)

[English](README.md) · **中文**

[为什么不是又一个 linter](#它为什么不是又一个-linter) · [三十秒跑一遍](#三十秒跑一遍) ·
[十秒看见它抓什么](#十秒看见它抓什么) · [六个指标](#六个指标) ·
[不做什么](#不做什么) · [目录](#目录) · [命令速查](#命令速查) · [怎么参与](#怎么参与)

> AI 写的代码，改完你还看得懂吗。

vibe coding 出的问题几乎全是慢性病：没有哪一天突然崩，只是每天退一点点。
所以它不做判卷，做保健——定期量六个指标，记下每次的数，看哪条在退。

静态检查告诉你「这段代码有问题」。治理器多回答一个问题：**这段代码的标准被改过没有。**

它记基线、记每次分数、记你驳回过什么。因为 AI 改代码最危险的不是写错，
是把判据一起改了还自圆其说。

```
  体检 D:/我的项目
  总分 74 ／ 100 · 尚可

       症状        得分  结论
  ----------------------------------------------------------------------------
  S1   规范        65  156 个源文件／829 个函数：2 处 import 了没用（同类共 5 处）
  S2   膨胀       100  单文件最大 312 行，没有一个超过 800 行
  S3   漂移        88  文档提到过 150 个文件（覆盖 96%）；3 个改了代码没动文档
  S5   缺陷        92  代码里 0 处 TODO／静默吞异常 0 处
  S6   红线        25  这个仓库没有任何红线清单：156 个 .py 全都可以被随意改写

  先做这三件
  ----------------------------------------------------------------------------
  1. 统一 43 个文件的命名：87 处空壳名（tmp／data／val 这类）先改掉
     坐标：lib/docs_page.py:96
```

---

## 它为什么不是又一个 linter

SonarQube、CodeQL、GitHub Code Quality 都在回答「**按当前规则，这段代码好不好**」。
这个问题它们比你做得好，别在这条路上跟它们比。

而且它们大多**只回答一次**：此刻合不合规则。至于比上个月好了还是差了，
那得你自己去比。治理器问的是另外两个问题——**你有没有在退**，**规则本身有没有被悄悄改过**。

第二个问题的区别，在你和 AI 一起写代码时才会显出来。AI 改完算法，报告写得通顺，
测试跟着改绿，文档跟着改对——三层互相印证，全套自圆其说。你读一遍看不出问题，
因为每一行都合理。只有跨时间、跨版本比对，才能发现标准被动过。

所以它做的是记账，不是检查：

| 它记什么 | 用来回答 |
|---|---|
| 文件哈希基线 | 这个文件从什么时候开始就不是原来那个了 |
| 每次体检的分数 | 改完之后到底好了没有，还是只是看起来好了 |
| 你驳回过的建议 | 哪些是假警报，别再拿同样的理由烦你 |
| 闸门命中记录 | 红线到底拦过东西没有，还是只是挂在那里 |

## 三十秒跑一遍

只依赖 Python 标准库，装了 Python 就能跑。桌面面板额外需要 PySide6（可选）。

运行这三行：

```bash
git clone https://github.com/abrahamchu1/code-governor.git
cd code-governor
python gov.py check /path/to/your/project
```

不需要配置文件，不需要先「导入工程」，不需要它是 git 仓库。
对任意目录都能跑——包括你刚用 AI 生成出来、还没想好叫什么的那个文件夹。

想要一份能发给别人的报告：

```bash
python gov.py check /path/to/your/project --html
# → reports/check-<工程名>.html（英文模式）／体检-<工程名>.html（中文）
#   单文件、无外链、断网能开
```

### 语言

默认中文。`--lang en` 换整份输出——表格、结论、证据句、HTML 报告、`--help` 全换：

```bash
python gov.py check . --lang en
export GOV_LANG=en          # 或者设一次环境变量，CI 就是这么固定的
```

`--lang` 写在命令哪一段都认，子命令前面后面都行——没人会写 `gov.py --lang en check`。

`--lang en` 覆盖：`check`（终端、`--changed`、`--html`）、`tune`、`status`、
`init`、`claim`、`case`、`backlog`、`ticket`（list／show／new／block／start／run／
submit／verify／close／notaken／wontfix／delete／audit／pick／review）、`gate`
（edit／pack／send）、`--to-ticket` 建出的单正文，以及所有 `--help`。

`tools/i18n_audit.py` 在 CI 里真跑 46 条命令，漏出中文就构建失败——它量的是
「英文读者看到什么」，不是「改了多少行」。有两样它故意不判：一是
`officers/align/source_audit.py`（独立入口，不是 `gov.py` 的子命令）；二是你自己的
数据——工单标题、备注、红线标签是你写的，写的时候什么语言就保持什么语言。审计
因此跑在临时状态目录上，不碰你真实的 `state/`。

## 十秒看见它抓什么

别信截图，让它自己生成一坨烂代码去查：

```bash
python tools/demo.py
```

它会在 `tmp/messy/` 里写一个故意写烂的 7 文件工程，然后体检：

```
  check D:/my-project
  score 31 / 100 · falling apart

       line       score  verdict
  ----------------------------------------------------------------------------
  S1   Standard       0  6 source files (py 6 / js·ts 0), 9 functions: 2 clo…
       · `load` is implemented 3 times identically (5 lines)  app.py
       · `save` is implemented 2 times identically (4 lines)  utils.py
       · whole file is byte-identical, copied 2 times  utils.py
  S5   Defects        0  3 TODO/FIXME/HACK markers (21.9 per 1k lines, oldest…
       · FIXME · the path separator is wrong on Windows (0 days)  config.py
       · HACK · skips validation, only for the test environment …  config.py
       · TODO · hardcoded for now, should read the env var later…  config.py
  S3   Drift         30  6 source files (py 6 / js·ts 0), 1 mentioned in doc…
       · public function `process` has no sentence saying what it…  app.py
  S2   Bloat        100  6 source files (py 6 / js·ts 0), 137 lines; 1 featu…
  S6   Red lines      —  this project has only 6 .py files — too small for o…

  do these three first
  ----------------------------------------------------------------------------
  1. Turn the 2 bare `except: pass` blocks into at least one log line each
     why: Swallowed exceptions leave no trace when things fail — the dire…
     done when: re-run check: swallowed exceptions drops below 2
     where: config.py:13
     where: config.py:21
```

上面是 `python tools/demo.py --en` 的真实输出，未删改。去掉 `--en` 就是中文版。

注意 S6 那一行是「—」，不是 25。六个文件的项目谈不上「改一处波及一片」，这条线对它
不成立，所以不打分——给 25 等于说「你做得很差」，给 100 等于说「你做得很好」，两句都是假的。
这个区别是整套设计的大半（见 DESIGN 第三节）。

示例是生成出来的，不是提交进仓库的：一个把烂代码当示例提交进去的仓库，会把自己也判成烂；
一个过不了自己体检的检查器，不值得跑。

## 灵魂：一份 vibe coding 保健计划

每天只退一点点：这个函数长了两行、那个文件多出一份拷贝、文档落后了一个版本。
每一处都不值得停下来修，于是都不修。等你发现改不动了，回头看是一百个
「当时先这样」叠起来的。慢性病不疼，但它一直在长。

所以它给的不是一份体检报告，是一份保健计划：定期量六个指标，哪条在退就收拾哪条。

保健和体检报告的区别只在两个字：**一次**和**一直**。体检报告给你一个结论，
你读完就放下；保健计划给你几个数，三十天后还能拿它跟今天比。

### 六个指标

这六个不是六个功能，是同一件事的六个面：**AI 改完的东西，你还敢不敢再改。**

| 指标 | 你什么时候会觉得疼 | 量的是什么 |
|---|---|---|
| **规范** | AI 越写越像一坨，同一个功能三个实现 | 重复代码、超长函数、深嵌套、空壳命名、同名不同义 |
| **膨胀** | 单个文件大到 AI 一次读不完，改 A 崩 B | 文件行数、目录文件数、模块职责是否发散、写得出来却一次都不跑却仍占行数的死代码 |
| **漂移** | 文档说一套、配置写一套、代码是第三套 | 文档覆盖、孤儿文件、公开函数有没有一句话说明、改了代码没动文档 |
| **缺陷** | 出了问题查不到原因，因为错误被悄悄吞了 | TODO 债务、静默吞异常、被跳过的测试 |
| **红线** | 几个关键文件被 AI 随手改了，你事后才发现 | 枢纽文件有没有保护、红线真的拦过东西没有 |
| **调优** | 知道该改，但不知道先改哪个；改完也不知道有没有变好 | 读你写的目标，定期自查，由模型判断先动哪一处、为什么、怎么算改完；判断落成工单，人复核 |

前五条各给一个分数，按权重算总分。第六条不出分——它是**动作**，不是状态。

**分数不是及格线，是体重秤。** 90 分不代表代码好，只代表这六个指标这周没退。
能让你采取行动的从来不是「总分 74」，是「S1 从 65 掉到 58，掉在重复代码」。
每次跑都往 `state/check_history.jsonl` 落一行，就是为了算这个差。

**第一次跑会很难看，这是正常的。** 历史欠账全在明面上，分数低不代表你做得差，
代表你终于看见了。这份东西的价值不在第一天的分数，在你第二十天还愿意跑它。

## 调优：让系统按你的目标自己找活干

前五条线是尺子，量完给你一个数。但「先动哪一处」不是尺子能回答的：
同样是差 10 分，一处是 40 行重复代码，一处是缺一句 docstring，杠杆能差十倍；
而杠杆取决于**这个项目想变成什么**——那是目标，不是指标。

所以调优这一段交给模型判断，不由阈值排序。整个闭环：

```
你写目标            .governor/goals.json
     ↓
定期自查            gov.py check（分数、差距、趋势）
     ↓
模型诊断            gov.py tune brief → 模型读 → 交回 JSON
     ↓
建议落单            gov.py tune apply plan.json（全部挂「等复核」）
     ↓
你复核 → 改 → 下一轮自查验证 → 目标推进
```

**第一步：写目标。** 放在项目里，跟着项目走，不跟着工具走：

```json
{
  "mission": "三个月内要能交给别人接手",
  "scores": {"s1": 90, "s3": 95},
  "items": {"静默吞异常": 0}
}
```

`scores` 按线给目标分，`items` 按指标点名要多少（指标名在体检报告的差距里能看到）。
不写也能用，只是模型只能按「普遍意义上的健康」判断。

**第二步：让模型看现状。** `tune brief` 出一份任务书，里面是目标、六线现状、
差距明细（已达标的会剔掉）、趋势、没结的工单、**你驳回过什么**，以及它不能做什么。

```bash
python gov.py tune brief --out .governor/brief.md
```

把这份交给 Claude、Cursor 或者任何模型，它按最后一节的格式交回一个 JSON。

**第三步：收回来。** `apply` 会校验——路径不存在的打回、没写验收的打回、
超过 5 件的只收前 5 件。建出来的单全部挂「等复核」，你可以点头也可以驳回。

```bash
python gov.py tune apply plan.json
python gov.py ticket block T-0007 --as ready   # 点头，这单才算接下
```

**进化发生在哪。** 不是系统变聪明了，是它**不再犯同一个错**：你驳回一条建议要写理由，
理由进否决记忆，下一轮任务书会把它摆到模型面前——同一件事它不会再提第二遍。

这也是为什么判据不跟着一起进化。分数是尺子，尺子随目标浮动，分数就一毛钱不值了。
模型可以提议「这条判据对这个项目不成立」（写在 `criteria_notes` 里），改不改你定。

**怎么做到「定期」。** 仓库里带了 `.github/workflows/check.yml`：push 就跑，
每周一也跑一次，结果写进 Actions 的 job summary，调优任务书存成 artifact。
分数低于 80 才失败——门槛不是「多少分算好」，是「别烂穿」，定太高会天天红，
天天红等于没有红。

自己的项目要用，把这一个文件抄进 `.github/workflows/` 就行，不用改。
本机定时也够：`0 9 * * * cd /你的项目 && python gov.py check`。

## 它怎么管住自己

上面是「它怎么帮你」，这一段是「它怎么管住自己」。

治理工具最容易犯的错不是漏检，是变成新的教条：判据一旦不可质疑，它就只是个
更啰嗦的规矩本，而你还得听它的。这类工具失效的方式也很具体——**它开始替你判断，
而它的判断没有代价**：判错了你不疼，于是慢慢就不看了。

七条，写在 `criteria.json` 的 `total_rules` 里，每条都有对应的代码实现，
不是墙上的标语：

| 约束 | 怎么落实 |
|---|---|
| 不得自行加规则、加校验、加软否决 | `criteria.json`／`redlines.json` 的签名一栏为空时，任何规则改动判无效 |
| 不得宣布自己合格 | `gov.py` 不提供 `pass`／`approve` 子命令，只有 `sign`，且记人名 |
| 判据必须是签过字的版本才生效 | 签名为空 → 所有输出降级为草案，不得作为阻断依据 |
| 关单必须回答「给规则加哪一条」 | 只修好一个不算结案；选「不修」必须写理由 |
| 不可逆动作之前必须过门 | `gate` 退出码 0 放行／1 拒绝，事后再查只能是补救 |
| 外发之前必须过门 | 含凭据一律拒绝，有登记也不放行 |
| 每个官每天最多交 5 条待决策 | 超出的折进去并计噪声，防止工具用数量淹没判断力 |

**AI 建议只到工单，不自己决定修不修。** 体检检出的每一条都标「等复核」，
人看完点头才动。红线是人的判断，工具不生成红线。

它检查自己现在是 90 分（S1 88／S2 100／S3 100／S5 92／S6 67）。差的那 10 分：

- **S6**：3 条红线只护住 7 个文件。有三个模块各被 2 个文件引用，但不算枢纽——
  红线不该为了满分把所有文件都圈进去，那是把红线变成装饰。
- **S1**：15 处长函数（最长一个 432 行）、34 处深嵌套（最深 7 层）、命名问题覆盖
  18% 的文件。这些都是真的，改得动，只是还没改。

它自己把这些报出来了，没有藏——一个报不出自己缺点的检查器，报别人的缺点也不可信。

## 动手前：简报与地图

`check` 回头看——代码变成了什么样。下面两条**往前看**，看的是动手前那三十秒。
它们存在的原因是：这套工具要抓的从来不是「烂代码」，是**动手那一刻信息不在眼前**。

### `brief` —— 这条路径撞了什么

```bash
python gov.py brief src/core.py
```

只回答三个问题：撞了哪几条红线（绝对／提示两级）、哪几条总则适用**且为什么**、
改完会连累谁。它从不拦截——拦截是 `gate` 的事。会自己判的简报等于凭空多出第九个官。

三条硬约束：

1. **内容全部从 `criteria.json` 与 `redlines.json` 生成。** 规范有第二份手抄本，
   两份迟早说法不同。
2. **只列命中的。** 每次把总则全铺一遍，是很有礼貌地说「什么都没说」。
3. **图旧了先说，再给数字。** 过期的影响面比没有更坏——它看着精确。

`brief --agents <工程>` 顺手写那个工程根上的 `AGENTS.md` 受管区块：只替换
`<!-- 治理器:begin -->` 与 `<!-- 治理器:end -->` 之间的内容，外面几十 KB 手写入口一字不动。

### `map` —— 谁引用谁

```bash
python gov.py map build -p .        # 扫一次，落 state/map-<target>.json
python gov.py map show              # 枢纽、副本、分裂、歧义python gov.py map show --tree       # 结构图：分成哪几块，谁压在谁身上
python gov.py map query lib/core.py # 谁引用我、我引用谁、有没有同源副本
```

红线是**名单**：人写的，写一条算一条，必然漏。依赖图是**关系**：扫一遍就是全部。
在一个真仓库上，一条判据散在五份代码里，名单上原来一条都没有。

它有三件事不肯猜：

- **只算能算的。** AST 扫 import，外加字符串里的 `.py` 字面量。靠 `sys.path.insert`
  运行时拼出来的路径记进 `unresolved`——猜错比留空更坏，留空人还会去查。
- **副本用内容哈希定，不用名字猜。** 归一化（CRLF→LF、去尾空白）后 sha256 全等
  才算「逐字节同源」；名字相同只是「同 stem 多份」，那是线索不是结论。
- **歧义要显形。** 一个 import 名对应多个文件时，全部记下并标 `ambiguous`，
  且这些边**不计入入度**。计进去，「1 个文件引用它」就变成「9 个文件引用它」——
  一个看着很精确的假影响面。

地图还分出四种长得像、其实完全不同的副本：

| 形态 | 它是什么 | 该怎么办 |
|---|---|---|
| 逐字节同源 | 同一棵树里两处各一份 | 改一份就得改全组 |
| 打包副本 | 同一份逻辑的发布形态（`engines/` 与源树） | 差异是设计，发版时同步 |
| 真源 + 转发壳 | 已经改造成壳了 | 已收口，只改真源 |
| 已分裂 | 人以为是同一份，其实各改各的 | 最危险的一种，现在就得决定 |

最后一种是这个功能存在的理由：逐字节相同的副本还能靠哈希查出来，
**曾经相同**的那些查不出来。有人改了其中一份，其余几份还是老逻辑，
而任何地方都不会报错。

打包目录不叫 `engines/` 就在 `config.json` 的 `map.mirror_dirs` 里改。
没有任何配置文件时，`map build -p <目录>` 对任意目录也能用。

## 红线那一栏为什么经常是空的

你可能会看到 S6 得 25 分，或者显示「—」。这不是没做完：

- **「—」**：项目文件太少（默认 10 个以下），谈不上「改一处波及一片」。
  这条线对它不成立，不参与打分——给小项目打 25 分等于说它做得很差，是假的。
- **25 分**：项目够大，但确实一条红线都没有。枢纽文件被谁都能改，这是真缺口。

红线清单要人写，工具不会替你决定「哪些文件不能动」。这是刻意的：
一个会自己给自己上闸门的工具，是这套东西最危险的失效方式。

## 不做什么

指着一个真工程跑之前先看这一段，因为下面每一条都是决定，不是缺口：

- **不找 bug。** S5 数的是被吞掉的异常和 TODO 标记，它不知道你的代码对不对。
  S5 满分只说明「没看见明显问题」，不说明「它能跑对」。
- **不替你改。** 没有 codemod、没有自动格式化、没有重写。每一处改动都要经过人。
  自动修会让分数变好而代码没变好——那正是这东西存在的理由。
- **不做安全审计。** `gate --action send` 只在你外发文件前扫一眼凭据的形态，
  那是安全带，不是安全评审。
- **不懂你的意图。** 一个 200 行的函数如果本来就是一件事，和那个本该拆成四件的
  200 行函数，得分一样。分数是开口聊一次的理由，不是判决书。
- **`check` 里不调模型。** 打分必须离线可复现、零成本。模型判断在 `tune` 里，
  由人读。
- **拦不住你无视它。** 没有东西能阻止你删掉 `state/check_history.jsonl` 从头开始。
  它记录，不执法。
- **不删你的文件。** 磁盘清理属于操作系统，不属于治理层；一个承诺「只报不动」的工具
  更不该带这个能力。这里唯一会「删」的是 `ticket delete`，它把工单挪进回收文件，
  永远不碰你的文件。
- **不做业务复盘。** 「赚不赚钱 / 用户满不满意」是生意的判据，不是代码的指标。
  它被拆出来的那个私有母体里有一套「收益／效率／架构」三轴复盘，那是绑在那台机器的
  数据上的，不随本仓库发布。能通用的部分在 `tune`：它出任务书，由人读答案。
- **不提供第二套界面。** `check --html` 给不在这个仓库里的人一份能直接发的报告，
  `panel` 是日用的桌面面板。再做一个单文件网页面板，等于让同一批数字有三个地方
  各自漂移。

## 想长期用：接一个工程进来

三十秒那条路是「查一次就走」。想让它长期盯着，需要把工程导入：

```bash
# 0. 先勘查，再登记（默认只出草案，--apply 才写进 config）
python gov.py adopt /path/to/project
python gov.py adopt /path/to/project --apply --with-redline
# 1. 编辑 redlines.json：写清哪些文件不能动、为什么不能动
# 2. 封基线：把受保护文件此刻的指纹记下来
python gov.py init
# 3. 之后要动它们，先登记——登记过的不算偷偷改
python gov.py claim -m "改了什么" --impact "影响面" -p 路径
# 4. 谁想动红线，门当场拒绝
python gov.py gate --action edit -p 路径
```

判据在 `criteria.json`，红线在 `redlines.json`，**都是数据不是代码**，改它们不用改 Python。
`config.example.json` 是一份可以直接抄的模板，主要用来配 `gate send` 的敏感资产清单。

**第一次封基线之后，你会经历一段「到处都红」**，这是正常的：基线刚建，
所有历史欠账都在明面上。它的价值在第三十天——那时你能看出「哪些标准被人悄悄动过」。

## 桌面面板

命令行一次回答一个问题；面板把每一块分开一页，页里把它摊开：左边是尺子，
中间是这一轮量到的，右边是离达标还差多少。

- **项目** —— 选目录就是导入，选完当场跑初次体检；总分、六条线、`config.json`
  里已登记的工程（双击切过去）。
- **规范** —— 尺子本身：`AGENTS.md` 原文、`criteria.json` 的五原则、总则与数字达标线。
- **膨胀** —— 规则对实测：每一条规则后面跟着打破它的那个数。
- **漂移** ｜ 对齐目录：一份说明管一个目录，跟同目录代码比谁新；有代码却没说明的
  目录单独占一行，写「缺说明」。
- **调优** —— 项目目标（`.governor/goals.json` 的使命、按线的目标分、按指标的目标值），
  加上这一轮先动哪一处。
- **缺陷** —— TODO、吞掉的异常、积压的单，三类分开数。
- **红线** —— 清单本身：锁了哪些文件、哪条是硬拦、为什么锁。
- **工单** —— 池子里有什么，外加两个「一句话就能做完」的动作（新建、不修）。
  提交待验、验证、关单要 claim 与回归命令，留在命令行。
- **体检** —— 六条线并排看分数，加上历史走势。

```bash
pip install pyside6
python gov.py panel            # Windows 上也可以直接双击 panel.bat
python panel.py --path D:/任意仓库    # 对着别的仓库起面板
```

面板只读，而且不装样子：它不写任何文件，体检是 shell 出去跑 `gov.py check --json`，
工单池走 `lib/` 读。所以面板里看到的，就是命令行刚才算出来的那份——没有第二套实现
可以漂。

桌面快捷方式，带图标、不闪黑窗：

```bash
python tools/make_shortcut.py                 # 桌面
python tools/make_shortcut.py --where start   # 开始菜单
```

快捷方式绑到「跑这个脚本、且能 `import PySide6`」的那个解释器。没装 PySide6 时，
`gov.py panel` 只打印一行修法而不是回溯；`tools/launch.py`（快捷方式真正启动的东西）
会把错误弹窗给你，并写进 `state/launch-error.log`——双击没反应是最难查的一类故障。

## 目录

```
gov.py              命令行入口；子命令都挂在这里，实现分散在 lib/
panel.py            桌面面板：三页、只读（可选，要 PySide6）
panel_base.py       共用控件工厂，七页/三页长得像同一个软件就靠它
lib/                底座：路径与读写、凭据扫描、工单状态机、事中门、体检聚合
lib/map.py          依赖图：AST import + .py 字面量，副本靠内容哈希定
lib/mapview.py      同一张图缩成块、层、坐标（纯函数，不碰界面）
lib/brief.py        动手前简报；顺带生成 AGENTS.md 的受管区块
lib/rsign.py        判据表与红线清单的签名状态（摘要、不代签）
lib/align.py        文档锚点：让行号跟着句子走
lib/mdanchor.py     一句话的折叠、指纹、定位（hit/moved/fuzzy/lost）
lib/adopt.py        登记前先勘查一个目录
lib/bloat.py        膨胀规则：看、改、记流水
officers/redline.py 红线官：基线 vs 现在，禁止型与配对型
officers/guard.py   守门官：最近改过、但没登记的文件
symptoms/           六条症状线，一条一个文件，互不依赖
officers/align/     源码解析器（S1 复用：import 图、克隆检测、同名不同义）
tools/demo.py       生成上面那个故意写烂的示例工程；写进 tmp/，不进版本库
tools/i18n_audit.py 英文模式跑一遍，看还有没有中文漏出来；漏了就构建失败
tests/              测试套件，改完先跑这个
SKILL.md            给 AI 用的操作手册（英文原版；中文副本 SKILL.zh-CN.md）
AGENTS.md           同上，自动加载的短版入口（中文副本 AGENTS.zh-CN.md）
criteria.json       判据表（数据，不是代码）
redlines.json       红线清单（数据，不是代码）
config.example.json 配置模板：抄成 config.json 再改
catalog.example.json 名册模板：哪几份文档该挂断言
scope.example.json   扫描范围与变量表模板
DESIGN.md           为什么这么设计——讲取舍不讲用法（中文副本 DESIGN.zh-CN.md）
CONTRIBUTING.md     怎么参与：环境、三道闸、代码约定、以及什么明确不做
SECURITY.md         它拿你的代码做什么，以及什么算安全漏洞
.github/            CI、issue 表单、PR 模板
```

## 命令速查

```bash
python gov.py check <目录>               # 六条线体检，对任意目录都能跑
python gov.py check <目录> --json        # 完整数据
python gov.py check <目录> --html        # 另存独立 HTML 报告
python gov.py check <目录> --to-ticket   # 检出的问题落成工单（全部标「等复核」）
python gov.py check <目录> --changed     # 只查 git 改动过的文件（pre-commit 用）
python gov.py init                       # 封红线基线
python gov.py status                     # 一眼看完：红线、工单、上次体检
python gov.py ticket list                # 工单池
python gov.py gate --action edit -p 路径  # 事中门：这个文件能不能动
python gov.py gate --action send -p 文件  # 外发前查凭据，命中即拒
python gov.py panel                      # 桌面面板（要 pyside6）

# 两条 AI 真正常用的（见下面「动手前」一节）
python gov.py brief <路径>               # 这条路径撞了什么、会连累谁
python gov.py map build -p <目录>        # 谁引用谁，建一次图
python gov.py map query <路径>           # 一个文件的影响面：谁引用它、有没有副本

# 跨时间比对，以及让它别自我放水
python gov.py run                        # 跑官员（默认预演）
python gov.py run --live                 # 真落盘，顺手刷日报
python gov.py report                     # 把各官结论合并进 reports/
python gov.py hourly                     # 每小时那一趟：只看红线与登记
python gov.py redline sign --by <名字>   # 给红线清单签字（人的动作）
python gov.py criteria sign --by <名字>  # 给判据表签字（元规则的另一半）
python gov.py align heal --write         # 让文档锚点跟上句子
python gov.py align gaps --scope scope.json  # 到底欠多少账：按名册算，不按扫到的份数
python gov.py adopt <目录>               # 登记前先勘查

python -m unittest discover -s tests     # 测试
```

全部子命令用 `python gov.py --help` 看，每个都有 `--help`。

### 名册：什么才算欠账

`align gaps` 只回答一件事——哪几份文档写着规则，却没有锚点记着这些规则在哪一行。
它以前答的是「所有读起来像在写规则的文档」，这个数永远偏大：取证快照、草稿、
写给自己的笔记都符合那个形态，于是清单永远清不完，也就没人照着做。

把 `catalog.example.json` 抄成 `catalog.json`，分母就变了：名册里没有锚点的算欠账，
名册外的一律降成候选池。要管候选，先把它加进名册——入册是个决定，所以留给人，
工具不替你做。没有这份文件就还是按形态判断，行为不变。

## 给 AI 用

这套工具的主要使用者不是人，是 AI——因为改代码的是它。而它有一个结构性缺陷：**改完之后它不知道改了什么。** 每一处改动单独看都合理，测试跟着改绿，文档跟着改对，三层互相印证，恰好是最查不出来的偏离。

所以仓库里带了两份给 AI 的说明书：

| 文件 | 给谁 | 怎么生效 |
|---|---|---|
| `AGENTS.md` | Codex / Cursor / Gemini CLI / Jules | 放仓库根目录，自动读 |
| `SKILL.md` | Claude Code、WorkBuddy 等带 skill 机制的工具 | 见下 |

**Claude Code：**

```bash
mkdir -p .claude/skills/code-governor
cp SKILL.md .claude/skills/code-governor/SKILL.md
```

**任何对话框（ChatGPT、Claude 网页版）：** 把 `SKILL.md` 全文粘进对话，加一句「在这个仓库里干活时按它来」。

两份文件的重点不是命令列表，是**禁止清单**——AI 最容易犯的四个错：自己改判据让分数好看、自己宣布合格、跳过登记改红线文件、把检出的问题自己批量修完。这四条都写死了，理由也写了。

`SKILL.md` 里还有一句值得人读的：分数掉了先分清**是代码变差了，还是判据被人改了**。如果是后者，你在代码里找不到任何对应的退化——这正是这个工具存在的理由。

## 怎么参与

最有用的一份报告不是功能建议，是**误报**——它报了一条，而那其实没问题。
一个天天喊狼来了的打分器，一周之内就会被关掉，然后它什么都保护不了。这里的
阈值是在一个四万行的工程上调出来的，换你的代码库一定不准，那份不准就是最值得
交回来的东西。

- [误报](.github/ISSUE_TEMPLATE/false-positive.yml) · [Bug](.github/ISSUE_TEMPLATE/bug.yml) · [新指标](.github/ISSUE_TEMPLATE/indicator.yml)
- [CONTRIBUTING.md](CONTRIBUTING.md) —— 环境、三道闸、代码约定，以及明确不做的事。

真正想要的，按顺序：

1. **真工程上的误报。** 两个文件就够复现一条。
2. **一段录屏**——asciinema 或几秒的 GIF。README 里有真实输出，但没有会动的东西。
3. **文档翻译。** 已经有 `README.zh-CN.md`，别的语言也欢迎。
4. **`pipx install` 打包。** 没做是因为工具假定自己躺在自己的 `lib/` 旁边；
   要做到路径无关是一次真重构，不是往 `pyproject.toml` 里写几行。

## 它从哪来

这个工具不是设计出来的，是长出来的。

2026 年 11 月，我用 AI 写一个四万行的系统（引擎、打包、调度、自愈全在里面）。
写到第三周发现一件事：**我改不动它了。** 不是因为代码难，是因为我不知道自己改了什么——
每个功能都能跑，每份报告都通顺，但我说不清「这个文件为什么存在」。

于是先做了两个小工具：一个扫磁盘垃圾，一个比对文档和代码。后来发现它们要的是
同一件事——**留痕**，就合成一个，加判据、加调度，成了现在这样。那两个小工具原样
留在 `officers/` 里，就是现在的保洁官和对齐官。

它的判据是从真实事故里长出来的，不是为了覆盖而覆盖：
「关单必须回答给规则加哪一条」是因为我关过一堆「修好了」但没改规则的工单，
下次换个文件又犯；「不得宣布自己合格」是因为它第一次跑就给自己打了 92 分。

## 许可

MIT
