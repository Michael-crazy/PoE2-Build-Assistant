# MCP 的数据（POBG 整合阶段 1）

MCP（`pobg` 服务）读的数据和助手、助手的 PoB 用同一份抓取：编年史页面缓存（`scripts/poe2db_fetch.py`）
和助手的中文表（`data/terms/`）。生成器是 `ops/pobg_data.py`，结果写进 POBG fork 的 `data/zh_cn/`，
在 fork 上提交，再把 `sources/pobg.json` 的 `commit` 改成那个提交。打包时 `data/` 随 fork 的固定提交
一起进包（`PoB/pobg/data/zh_cn/`），`run_pobg.py` 设 `POBG_DATA_DIR` 指向它，`version` 工具读里面的
`manifest.json`。

## 一条命令

新赛季（或编年史改版）照常跑助手的更新，加上 `--pobg`：

```
python3 -B ops/poe2db_update.py --engine <PoB 检出> --pobg <POBG fork 检出> --luajit <luajit> --refresh-before <ISO 时间>
```

`pobg` 这一步在助手自己的表更新之后、`consistency` 之前，调用：

```
python3 -B ops/pobg_data.py --pobg <POBG fork 检出> --engine <PoB 检出> [--cache <页面缓存>] [--offline] [--only 步骤,...]
```

页面缓存默认是 `$POE2DB_CACHE`，没有就用项目共享的 `/mnt/project-files/cache/poe2db-cache`（存在时），
再没有就是 `~/.local/state/poe2-assistant/poe2db-cache`。POBG 的采集器通过 `POBG_POE2DB_CACHE`
走同一个缓存，同一页只抓一次，请求间隔 4 秒（几个进程之间也是）。

## 步骤（`--only` 可选其中几个）

| 步骤 | 做什么 | 依据 |
| --- | --- | --- |
| `passives` | 天赋树：PoB 引擎 `src/TreeData/<最新>/tree.lua` 的节点和词条 + 编年史 1.0 树文件的位置，简体名和简体词条用助手的 `passives.json`（`ops/pobg_tree.py`） | 树版本跟引擎走 |
| `items` | 底子、暗金、词缀（POBG `collect_items`，`/us/` 和 `/cn/` 页） | 1.0 起 `Shields` 是目录页，盾牌和它们的词缀在 `Tower_Shields`、`Crest_Shields`、`Targes` 三页，`Shields_str*` 三页已经 404 |
| `currency` | 通货（POBG `collect_currency`） | |
| `glossary` | 关键词表（POBG `src.zh_cn.overlay glossary`，`Keywords` 页 us/cn） | |
| `gems` | 技能、精魄、辅助宝石（POBG `collect_gems`，英文宝石页） | |
| `names` | 名称统一成助手的：暗金、底子按英文名（`uniques.json`、`bases.json`），通货按页名（`stackable_currency.json`），宝石按页名（`poe2db-1.0/*_gems.json`），宝石说明用 `gem_tooltips.json` 的简体（`ops/pobg_names.py`、`ops/pobg_gems.py`） | 助手和 MCP 说同样的词 |
| `index` | PoB 宝石索引、实体索引（`lookup_entity`）再按助手名称改一遍、属性族；复制到 fork 的 `data/zh_cn/`，写 `manifest.json` | |

生成器在 `--work`（默认 `~/.cache/poe2-assistant/pobg-work`）里放一份 fork 的工作副本（含未提交的
改动，`src/zh_cn/catalog.json` 就是生成器的配置），采集器在那里读写 `data/`。只替换 fork `data/zh_cn/`
下生成的几个数据集（`passive_tree`、`items`、`currency`、`kg`、`catalog`、三类宝石）；剧情（`campaign`）
和地图（`atlas`）不重新生成，原样保留，并用来建索引。
这两组按 POBG `src/zh_cn/README.md` 的步骤在另一份检出里收集，再用 `python -m src.zh_cn.overlay copy` 放进来
（现在的是 2027-01-01 收集的 1.0 数据）。收集前先重抓章节、任务和引路石页：
`python3 -B scripts/poe2db_fetch.py --max-age 2 pages --langs us,cn Act Act_1 … Act_6 Quest Waystones`，
缓存里的旧页会让任务比上游少。

## manifest.json

`format`、`built_at`、`generator`、`assistant_commit`、`pob_commit`（`sources/pob-branch.json` 的 head）、
`engine_commit`、`tree_version`、`terms_version`、`pob_tree_version`、`sets`、`counts`（每个 jsonl 的记录数）。

## 检查

- `ops/test_pobg_data.py`：天赋树合并、名称统一、索引改名、工作副本和复制规则。
- 生成后：`lookup_entity` 能用助手的中文名查到宝石、暗金、底子、通货；`path_to`、`export_pob` 用新树。
  包上的冒烟检查（`ops/pobg_smoke.py`）在发布前跑。
