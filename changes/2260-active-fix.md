- If a late review fix is already active, stopping the original job through `ccx_decide` now distinguishes
  an ordinary finish from a confirmed stop, a pending request or an unconfirmed exit. The reply includes
  processes left running by the original job (#2260). A fix whose own ccx was gone is said to have ended only
  when the stop found nothing of it running.
