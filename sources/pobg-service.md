# 助手托管的 MCP 服务（POBG 整合阶段 2）

包里的 MCP 服务由助手自己的入口 `scripts/assistant_mcp.py` 提供：它把 POBG（`sources/pobg.json`
固定提交，Michael-crazy/POBG 的 poe2-assistant 分支）当库导入，拿它的 `server`，去掉不该给用户的工具，
加上 `version`，再修几处国服用户会碰到的问题。POBG 的 fork 不用改。

## 启动方式不变

- 服务名仍是 `pobg`，用户已经配好的 `PoB\python\python.exe PoB\pobg\run_pobg.py` 继续有效，
  `显示MCP配置.cmd` 打印的配置也不变。
- `run_pobg.py`（`ops/build_u01_package.py` 的 `POBG_LAUNCHER`）把 `pobg/`、`pobg/lib` 和
  `backend/scripts` 放进 `sys.path`，然后运行 `assistant_mcp`（以前是 `src.tools.mcp_server`）。
- `assistant_mcp.py` 是 `BACKEND_ENTRIES` 之一，随 backend 部分（普通模式）更新。
- 仓库里试跑：`POBG_HOME=<POBG 检出> python scripts/assistant_mcp.py`（Python 要装好 POBG 的依赖）。

## 工具

保留 POBG 的查询和构筑工具，加上助手引擎在的时候的 `pob_current_build`、`pob_calculate`，
完整清单是 `assistant_mcp.TOOLS`，提示词是 `PROMPTS`（build_guide、status）。

去掉的（`REMOVED_TOOLS`、`REMOVED_PROMPTS`）：

| 工具 | 原因 |
| --- | --- |
| `update_data`、`refresh_gem` | 数据随助手更新，不在 MCP 里单独下载 |
| `data_status` | 换成 `version` |
| `pob_check`、`pob_check_settings` | 这是检查用户自装 PoB 的；助手的 PoB 引擎由 `pob_current_build`、`pob_calculate` 负责 |
| 提示词 `update` | 同 `update_data` |

`pob_update`、`install_desktop` 本来就只是 POBG 的命令行，不是 MCP 工具。服务说明、`build_workflow`
和工具说明里提到这些工具的句子也一起改掉。

`version`：助手版本和日期、固定的 PoB / EE2 / POBG 提交（包里读 `PoB/版本.json`，仓库里读
`release/changelog.txt` 和 `sources/*.json`），数据的天赋树版本和各数据集的记录数、抓取日期；
`POBG_DATA_DIR` 指向生成的数据时再加上它 `manifest.json` 的版本字段（阶段 1 的数据）。

## 中文修正

- 职业和升华名用助手 1.0 数据（`data/terms/pob-localization/passives.json`）的简体和繁体名，
  再加“武僧”“女术士”等常见叫法。MCP 天赋数据里还没有的 1.0 职业和升华（决斗者、暗影、深渊巫妖……）
  在 `path_to`、`export_pob` 里给中文说明，不再是英文报错；阶段 1 的数据进来后自动能用。
  `verify_build` 把职业或升华名当天赋查时，说明它是职业或升华。
- 天赋的中文行去掉 poe2db 粘在后面的内部属性 ID（如“+5 任意属性base strength 5 …”），
  `path_to`、`get_passive`、`passives_with_stat` 等都用清理后的数据。
- `crafting_options`（POBG 0.21 起）的规则和做法说明用 `src/zh_cn/crafting_rules.json` 的简体文字，用词来自编年史 /cn/ 页。
  上游新增而还没有简体的规则显示英文。`reference_builds`（天梯对照）上游 0.20 已去掉。

## 检查

- `scripts/test_assistant_mcp.py`：表和辅助函数；有 POBG 时（`POBG_HOME`、`POBG_PYTHON`）起服务检查
  工具清单（POBG 新增工具没归到 `TOOLS` 或 `REMOVED_TOOLS` 就失败）、去掉的工具没被提到、
  中文修正和 `version`。
- `ops/pobg_smoke.py <包>/PoB`：像 AI 客户端一样用 stdio 启动 `pobg/run_pobg.py`，握手、列工具、
  调 `version`、`lookup_entity`、`path_to`。`ops/test_pobg_service.py` 按包的布局搭一个小包跑它。
- CI 的 `mcp` 任务检出固定提交的 POBG、装它的依赖（Linux 不装 pywin32），跑上面两组测试。
  Windows 包上的冒烟检查放到发布流程里（阶段 5）。
