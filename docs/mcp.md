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

<!-- NEW-SEASON: 第 1 阶段确认后填写 -->

### 发版前的核对（自动）

合并一个在 `release/changelog.txt` 顶部加了新版本行的 PR 就会自动发版。发版前有两道检查，任何一道不过都不发版、不打 tag：

1. **MCP 数据核对**（`ops/pobg_release_check.py`，发版流程的 plan 任务里跑；PR 的测试里也跑，PR 加了新版本行时才会失败）。
   `data/pobg/manifest.json` 记着生成时用的 PoB、POBG 提交，读过的助手数据文件和生成文件的 sha1，以及覆盖率。下面任何一条不对就拦：
   - `pob_commit` 不是 `sources/pob-branch.json` 的 `head`（跟了 PoB 却没重新生成 MCP 数据）；
   - `pobg_commit` 不是 `sources/pobg.json` 的 `commit`；
   - 助手数据（`inputs`）在生成之后改过；
   - `data/pobg` 里的文件和清单对不上（缺、多、手改过）；
   - 覆盖率低于门槛：每类至少 99%，职业和升华要 100%（`COVERAGE_MIN`）。

   本机先看一遍：`python3 -B ops/pobg_release_check.py --report`。不过时按提示重新生成 `data/pobg`（见上一节），提交后再发版。
2. **打包版冒烟测试**（`ops/pobg_smoke.py`，`ops/release_build.py` 打完包就跑，用包里自带的 Python 在 Windows 上启动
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
  python3 -B ops/pobg_follow.py merge --work /tmp/pobg-follow --push --pin
  ```

  1. 克隆 fork 的 `poe2-assistant`，把上游 `main` 合进来（合并提交，不改历史，不强推）。
     有冲突就停下（exit 2），`/tmp/pobg-follow/report.md` 列出冲突文件；在 `/tmp/pobg-follow/pobg` 里解决并提交后，
     用 `--resume` 接着跑检查。
  2. 五项检查，报告写在 `report.md`：
     - `pytest`：POBG 自带测试，只算合并后新出现的失败；
     - `tools`：工具清单测试。上游新增或去掉了工具会失败，要决定新工具留不留（加进 `assistant_mcp.TOOLS` 或 `REMOVED_TOOLS`）；
     - `package`：按包布局启动服务，用 `data/pobg` 跑冒烟测试（上游改了读表格式会在这里失败）；
     - `data`：用合并后的 POBG 重新生成 `data/pobg`，和仓库里的比；有变化就要在 PR 里一起提交新表；
     - `requirements`：`uv.lock` 的版本变化。版本变化会写进 `sources/pobg.json`；新增的依赖要手工加，并确认有 Windows x64、CPython 3.12 的包。
  3. 都过了，`--push` 把合并推到 fork 的新分支 `claude/pobg-follow-<上游提交>`，`--pin` 改本仓库的
     `sources/pobg.json`（`commit`、`upstream_base`、依赖版本）。开 PR，CI 再跑一遍；合并后把 fork 的
     `poe2-assistant` 快进到这个提交（普通推送）。
- 合并上游时 POBG 自己 `data/` 的变化可以不管：包里的 MCP 数据来自助手生成的 `data/pobg`。
