- The test review no longer passes when a reviewer's test raises an exception inside `subTest`, or when a test marked
  `expectedFailure` unexpectedly succeeds: both now count as failed tests (#1393).
