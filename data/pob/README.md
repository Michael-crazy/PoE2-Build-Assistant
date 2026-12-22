# PoB 数据副本

`QuestRewards.lua`：PoB（PathOfBuildingCommunity/PathOfBuilding-PoE2，MIT，许可见 [THIRD-PARTY-NOTICES.md](../../THIRD-PARTY-NOTICES.md)）
`src/Data/QuestRewards.lua` 在上游提交 `b21d413dc`（Update quest rewards for 0.5）时的原文。上游 #2951（v0.27.0）删除了这个文件，
1.0 的任务奖励改成天赋树上的剧情节点；POBG 的天赋树数据（`ops/pobg_tree.py`）仍要读它的章节表，PoB 检出里没有这个文件时用这份。
