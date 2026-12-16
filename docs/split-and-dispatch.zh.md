# 一句话分工去做

[English](split-and-dispatch.md) · 中文 · [#1200](https://github.com/SUPERD6/relayline/issues/1200)

装好 relayline 后，一句话就能让活分工去做，不用提 ccx，也不用记命令。Claude Code 或 Codex 里的助手会用自带的
`project-manager` 技能：把活拆成几块，定每块谁做，算出哪些能同时做，亮一张分工表，然后派出去、收回来、验收、汇报。

## 两种用法

**你来定怎么分。** 直接说：「拆成 4 个子会话，Codex 写后端，Claude 写界面，最后互相审」。块数、谁做什么、先后都照你说的。做不到的
（某家没装、你点的两块改同一个文件、钉的型号队列暂时不保留，#941）当场说明，并在表里写上换成什么。

**让它自己定。** 只说「这个项目分工去做」「几个一起做」（或 "split this up and get it done"）。助手自己拆、自己分配（按平常的
路由和本机的记录，不预设哪家更强），亮出表后直接开工：你说了分工，就算同意派活。下面几种仍会先问：某块要落到你没点名的按量付费的
一家、预计花费超过你设的上限、有撤不回的事、要合进主分支、项目规则要求审批。`routing.mode off` 时一块都不派，助手自己做。

**谁做什么不写死。** 顺序是：你这次说的；你让它记下的偏好；路由（档位和本机记录）；装了哪几家。说「以后审查都用 Gemini」
「写界面给 Claude」，它会记成角色（`ccx roles set review gemini:auto`；加 `--project` 只管这个项目，并优先于你个人的），告诉你记了什么，
下次自动照用。`ccx roles` 能看记了什么，`ccx roles unset <角色>` 能删（当时加了 `--project` 的也要加）；只是从以往运行里看出来的习惯，它只建议、不自己记。偏好的那家没装，
就说一句、换成装了的；审查尽量交给另一家，只有一家时用同一家的新会话，并写明不是跨家审查。组合随意，也可以完全没有 Claude
（Codex 写、Gemini CLI 审；Gemini CLI 是子 agent 适配器，还没真跑过）。

只给一个大任务、没提分工时，沿用原来的一句话提议（`ccx propose`）；活很小就直接做。只问「怎么拆比较好？」只给计划，不派。

## 你会看到什么

```text
| 批 | 块 | 做什么 | 谁做（谁定的） | 等谁 | 改哪些文件 | 怎么算做完 | 预计费用 |
|---|---|---|---|---|---|---|---|
| 1 | api | 登录接口和测试 | codex (你) | — | server/auth.py, tests/test_auth.py | `python -m pytest -q tests/test_auth.py` | $0.22 |
| 1 | ui | 登录表单 | claude (你) | — | web/login.tsx | `npm test -- login` | $0.18 |
| 2 | docs | 登录说明 | claude:haiku:low (路由) | api, ui | README.md | 没有检查 | $0.03 |

同一时间最多 2 块（并行上限 3；不共用文件的最宽一批：2）。
预计总费用：$0.43。
没有检查（做完靠读结果判断）：docs。
关键路径：api -> docs（约 56.0 分钟的工作量）。
```

表能保证的是「哪一家」：队列只记这一项，型号在这块开跑时才在那一家里选（表里写出的型号，比如 `claude:haiku:low`，是路由的
预估，#941）；收工汇报会写每块实际用的型号。表由 `python skills/task-split/scripts/split_plan.py check .ccx/split-plan.json --table zh`
打出来；计划放在 `.ccx/` 下，项目目录才不会被当成有改动。同一份计划交给 `ccx q add --plan`，
`ccx q run` 会让改同一个文件的块先后跑。收工时助手用同一张表加一列结果来汇报，并写明没验的。每一步怎么做、一块失败或额度用完或你改主意
时怎么办：`skills/project-manager/README.zh.md` 第 7 节。

实验性：只用假命令行验过（全部成功、一块失败、两块改同一文件、只装一家）；真模型听到这句话会不会用上这个技能，还没测。
