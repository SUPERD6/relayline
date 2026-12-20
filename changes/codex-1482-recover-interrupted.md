- An interrupted run now closes once even if its current attempt lacks an agent or model. Recovery keeps the recorded
  vendor and any usage tied to that attempt. Missing identity leaves the price unknown. Quota calculations and
  missing ledger rows now group every recovered attempt with no identifiable agent under `unknown`. Receipts for
  recovered attempts no longer borrow an earlier attempt's agent, model or effort (#1482).
  A saved attempt inherits missing fields only from the matching slot, with no conflict in agent, model,
  effort, vendor or CLI. Missing durations, including new attempts recovered without a usable start time,
  are counted in `seconds_unknown` and excluded from the total. During historical repair, a readable session
  total still counts toward the next run even if the original row must stay unchanged. Both repair and
  resume distinguish a recorded session total from the interrupted attempt's own usage. Recovery uses the same
  checks for all counters, retaining measured requests without estimating usage from a stale total.
  Recovery uses dated readings in time order. Damaged history does not imply a fresh session.
  Earlier session readings establish the starting count, even if the launch record is incomplete.
  A consistent undated count can advance the resume baseline without replacing a dated measurement.
  An invalid starting count cannot charge an interrupted attempt for the whole session. A later invalid
  reading cannot erase a confirmed increase. A request alone does not establish session growth.
  Repair ignores missing durations in unrelated, unchanged rows.
- 当前尝试缺少执行方或模型时，中断的任务也能正常结束，重试不会重复记账。恢复时保留已记录的厂商和能确认属于这次尝试的用量。
  缺少执行方或模型时费用保持未知。计算额度和补写账目时，所有无法确认执行方的恢复尝试都计入 `unknown`。
  恢复尝试的回执不再沿用上一次尝试的执行方、模型或推理强度（#1482）。
  已保存的尝试只有在序号一致，且执行方、模型、推理强度、厂商和命令行工具都没有冲突时才补齐缺失字段。
  用时不明的尝试，包括恢复时缺少有效开始时间的新记录，单列在 `seconds_unknown` 中，不计入总用时。
  修复历史账目时，即使某行必须保持原样，下一次运行仍会扣除该会话已有的可信累计用量。
  修复和续跑都区分已记录的会话累计值和中断尝试自己的用量。恢复时也核对全部累计值。
  带时间的读数按时间顺序核对，旧记录损坏时不会据此认定会话刚开始。
  启动记录不完整时，可以从会话中找回开始前的累计读数。
  没有时间的可信累计值可用于下次续跑计算，已经确定的本次带时间读数仍保留。
  起始读数损坏时不会把整段会话算给本次尝试。后来的异常读数不会抹去已确认的增长。
  只有单次用量时保留实测值，不据此推算会话累计值。无关记录不会仅因缺少用时而计为跳过。
