- An interrupted run now closes once even if its current attempt lacks an agent or model. Recovery keeps the recorded
  vendor and any usage tied to that attempt. Missing identity leaves the price unknown. Quota calculations and
  missing ledger rows now group every recovered attempt with no identifiable agent under `unknown`. Receipts for
  recovered attempts no longer borrow an earlier attempt's agent, model or effort (#1482).
- 当前尝试缺少执行方或模型时，中断的任务也能正常结束，重试不会重复记账。恢复时保留已记录的厂商和能确认属于这次尝试的用量。
  缺少执行方或模型时费用保持未知。计算额度和补写账目时，所有无法确认执行方的恢复尝试都计入 `unknown`。
  恢复尝试的回执不再沿用上一次尝试的执行方、模型或推理强度（#1482）。
