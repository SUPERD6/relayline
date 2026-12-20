- An interrupted run now closes once even if its current attempt lacks an agent or model. Recovery keeps the recorded
  vendor and any usage tied to that attempt. Missing identity leaves the price unknown. Quota for an unidentified
  agent goes under `unknown` (#1482).
- 当前尝试缺少执行方或模型时，中断的任务也能正常结束，重试不会重复记账。恢复时保留已记录的厂商和能确认属于这次尝试的用量。
  缺少执行方或模型时费用保持未知。执行方不明的额度单列在 `unknown` 下（#1482）。
