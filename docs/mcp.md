# MCP（在 AI 客户端里问 BD）

安装包带一个本地 MCP 服务，名字叫 `pobg`：用 [POBG](https://github.com/Michael-crazy/POBG) 的查询和构筑工具，
数据是助手自己的 1.0 简体中文数据（和 PoB、助手显示的名字一样），数值由包里的 PoB 引擎计算。
服务由 `scripts/assistant_mcp.py` 托管，工具清单和去掉的工具见 [sources/pobg-service.md](../sources/pobg-service.md)。

## 给玩家：配置一次

1. 双击安装包里的 `显示MCP配置.cmd`。它按你电脑上的实际路径打印各客户端的配置写法，并存一份到 `MCP配置.txt`。
2. 按你用的客户端照做一次，然后重启客户端。支持本地 stdio MCP 的客户端都能用：Claude Code、Claude 桌面版、
   Cursor、VS Code（Copilot 代理模式）、Gemini CLI、Codex CLI、ChatGPT 桌面版、Cherry Studio 等。
3. 所有客户端填的都是同一条命令：

   ```
   命令：<安装包>\PoB\python\python.exe
   参数：<安装包>\PoB\pobg\run_pobg.py
   ```

   Claude Code 一行就能加：

   ```
   claude mcp add --scope user pobg -- "<安装包>\PoB\python\python.exe" "<安装包>\PoB\pobg\run_pobg.py"
   ```

- 不需要环境变量，也不需要另装 Python。
- 移动了安装包文件夹，要重新运行 `显示MCP配置.cmd` 并更新配置。
- 网页版 ChatGPT、网页版 Claude 只能连远程（HTTPS）MCP，用不了本地的 `pobg`。
- 问“我 PoB 里当前 BD 的 DPS 和抗性”这类问题时，助手（`启动中文PoB.cmd`）要开着。
- **数据跟着助手更新**：PoB 里检查更新时，MCP 的数据和程序一起更新，不用在 MCP 里单独更新，配置也不用改。
  更新时如果 AI 客户端正开着 `pobg`，先关掉客户端。
- 想知道 MCP 用的是哪一版数据，在 AI 客户端里让它调用 `version` 工具：会给出助手版本、PoB 固定提交和数据生成日期。

## 给维护者

### 新赛季：一条命令更新数据

MCP 数据（中文的天赋树、物品、通货、宝石等表）由 `ops/pobg_data.py` 从 PoE2DB 页面和 PoB 引擎生成，提交在
POBG fork 的 `data/zh_cn/` 里，包里是 `PoB\pobg\data\zh_cn\`。助手仓库只记 `sources/pobg.json` 指向的 fork 提交。

新赛季（PoE2DB 和 PoB 都换了新版本之后）跑一条命令：

```
python3 -B ops/poe2db_update.py --engine <PoB 检出> --pobg <POBG fork 检出> --refresh-before <赛季开始时间> --luajit <luajit>
```

- `<PoB 检出>` 要在 `sources/pob-branch.json` 的 `head`；`<POBG fork 检出>` 是 fork 的 `poe2-assistant`；
  `<赛季开始时间>` 用 ISO 格式，比如 `2026-12-12T00:00:00+08:00`。
- `--refresh-before` 把这个时间之前抓的缓存页面标成过期，重新抓。中断了再跑同一条命令会接着抓。
- 然后依次跑 fetch、terms、names、passive_pages、localization、gem_tooltips、pob、pobg、consistency 几步：先更新助手的
  `data/terms`，再在 POBG 检出里重写 `data/zh_cn`（`data/zh_cn/manifest.json` 记下生成用的 PoB 提交、天赋树版本、
  术语版本和每张表的记录数）。
- 抓页面每页至少等 4 秒，全量要几个小时（宝石约 2500 页，通货约 620 页，职业约 230 页）。

平时的小更新不用全量重抓：`--refresh-index DAYS` 只重抓索引页超过 DAYS 天的部分。只重新生成 MCP 数据：

```
python3 -B ops/pobg_data.py --pobg <POBG fork 检出> --engine <PoB 检出> [--cache <目录>] [--offline]
```

要用 POBG 锁定的依赖跑（在 POBG 检出里 `uv sync`，再用它的 `.venv/bin/python`）。系统自带的 Beautiful Soup 4.12.3
会丢掉两行词缀的第二行，生成器开头会检查，不对就停下。

**缓存**：PoE2DB 页面缓存的位置按顺序取：环境变量 `POE2DB_CACHE`；`/mnt/project-files/cache/poe2db-cache`（存在时）；
否则 `~/.local/state/` 下的默认目录。也可以用 `--cache <目录>` 直接指定。`--offline` 只用缓存、不联网。

生成器、各步骤和 `manifest.json` 每个字段的说明见 [sources/pobg-data.md](../sources/pobg-data.md)。

跑完之后：

1. 在助手仓库提交 `data/terms` 的变化；
2. 在 POBG fork 提交 `data/zh_cn`，推到一个新分支（普通推送），合并进 `poe2-assistant`；
3. 把 `sources/pobg.json` 的 `commit` 改成那个提交，开 PR。发版前的核对（下一节）会确认数据和这次发版对得上。

### 发版前的核对（自动）

合并一个在 `release/changelog.txt` 顶部加了新版本行的 PR 就会自动发版。发版前有三道检查，任何一道不过都不发版、不打 tag：

1. **MCP 数据核对**（`ops/pobg_release_check.py`）。发版流程的 plan 任务里跑一次（自己克隆 `sources/pobg.json`
   的提交），`ops/release_build.py` 拿到 PoB 和 POBG 检出后再跑一次；PR 的测试里也跑，PR 加了新版本行时才会失败。
   读固定提交里的 `data/zh_cn/manifest.json`，下面任何一条不对就拦：
   - `pob_commit` 不是 `sources/pob-branch.json` 的 `head`（跟了 PoB 却没重新生成 MCP 数据）；
   - `terms_version`、`pob_tree_version` 和助手的 `data/terms/pob-localization/passives.json` 不一样（术语更新了，数据没重新生成）；
   - `tree_version` 不是术语里的天赋树版本，或不是 PoB `GameVersions.lua` 的 `latestTreeVersion`；
   - `sets` 少了必需的一类（天赋树、物品、通货、kg、catalog、技能宝石、精魂宝石、辅助宝石）；
   - `data/zh_cn` 里的表和 `counts` 对不上：缺表、多表、记录数不一样，或者有表是空的。

   本机先看一遍：`python3 -B ops/pobg_release_check.py --pobg <POBG 检出> --engine <PoB 检出> --report`
   （不给 `--pobg` 时用 `$POBG_HOME`，都没有就临时克隆固定提交）。不过时按提示重新生成数据（见上一节），提交后再发版。
2. **查价认装备核对**（`ops/item_recognition_check.py`）。把主表 `data/terms/poe2db-1.0` 和 MCP 数据（只读）里的每件传奇、
   每个底子写成国服复制文本，走一遍查价用的翻译（`scripts/item_text.py`）；名字、底子或有中文的词缀翻不出来就拦。PR 的测试也跑。
   确实分不清的（编年史简体里两个底子同名）写在 `data/terms/recognition-known.json`，每条带原因。
   本机：`python3 -B ops/item_recognition_check.py --pobg <POBG 检出> --report`。
3. **打包版冒烟测试**（`ops/pobg_smoke.py`，`ops/release_build.py` 打完包就跑，用包里自带的 Python 在 Windows 上启动
   `PoB\pobg\run_pobg.py`）：握手、工具和提示清单要和 `assistant_mcp.TOOLS`、`PROMPTS` 完全一样，然后用简体名调用
   `version`（要报出本次版本号和 1.0 天赋树）、`lookup_entity`/`get_gem`/`supports_for`（火球）和 `path_to`（女巫、决斗者到反斥）。
   本机对一个解压的包跑：`python ops/pobg_smoke.py <包>\PoB --expect-version 0.1.13`。

PR 的测试（`.github/workflows/test.yml` 的 `mcp` 任务）还会在固定提交的 POBG 上跑 POBG 自带测试、工具清单测试和
按包布局的冒烟测试。

### 跟进上游 POBG

上游 [GGaryyy/POBG](https://github.com/GGaryyy/POBG) 不打 tag，只看 `main`。`sources/pobg.json` 的
`upstream_base` 记着 fork 最后合并到的上游提交。

- **发现**：`ops/upstream_watch.py check`（每天）会顺带比较上游 `main` 和 `upstream_base`，每个新的上游提交通知一次。
  手动看：`python3 -B ops/pobg_follow.py status`。
- **合并和检查**，固定步骤：

  ```
  python3 -B ops/pobg_follow.py merge --work /tmp/pobg-follow --engine <PoB 检出> --push --pin
  ```

  1. 克隆 fork 的 `poe2-assistant`，把上游 `main` 合进来（合并提交，不改历史，不强推）。
     有冲突就停下（exit 2），`/tmp/pobg-follow/report.md` 列出冲突文件；在 `/tmp/pobg-follow/pobg` 里解决并提交后，
     用 `--resume` 接着跑检查。
  2. 五项检查（数据先于 `tools`、`package`），报告写在 `report.md`：
     - `pytest`：POBG 自带测试，只算合并后新出现的失败；
     - `tools`：工具清单测试。上游新增或去掉了工具会失败，要决定新工具留不留（加进 `assistant_mcp.TOOLS` 或 `REMOVED_TOOLS`）；
     - `data`：用合并后的 POBG 离线重新生成 `data/zh_cn`（`ops/pobg_data.py --offline`，要 `--engine`，缓存可用 `--cache` 指定）。
       上游改了采集代码、表变了，就把新表作为单独一个提交加在合并后面；然后跑一遍发版前的数据核对；
     - `package`：按包布局启动服务，用这份数据跑冒烟测试（上游改了读表格式会在这里失败）；
     - `requirements`：`uv.lock` 的版本变化。版本变化会写进 `sources/pobg.json`；新增的依赖要手工加，并确认有 Windows x64、CPython 3.12 的包。
  3. 都过了，`--push` 把合并推到 fork 的新分支 `claude/pobg-follow-<上游提交>`，`--pin` 改本仓库的
     `sources/pobg.json`（`commit`、`upstream_base`、依赖版本）。开 PR，CI 再跑一遍；合并后把 fork 的
     `poe2-assistant` 快进到这个提交（普通推送）。
- 上游自己的英文数据（POBG `data/` 下 `atlas`、`campaign` 等）照常合并；`data/zh_cn` 是 fork 自己的，上游的变化只通过采集代码影响它，`data` 检查会重新生成。
