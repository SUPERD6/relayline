- A/B self-run sampling is now off by default (`defaults.ab_self_rate` 0, was 0.1): a routed task is no longer
  randomly handed back to the lead (#1530). `ccx ab`, the switch and the samples already collected stay; set
  `ccx config set defaults.ab_self_rate 0.1` to turn sampling back on.
