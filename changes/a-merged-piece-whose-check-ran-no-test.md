- `ccx batch --merge`: a piece whose check passed without showing anything (it ran no test, for one) is `unverified` and not done, unless a review passed the
  whole change. It is not begun again. A queue said so already. What the AI itself called partial or failed stays that after such a check, and gets its
  second try; when that says it did the rest, that word counts. A piece that had no other to be merged with is a run like any other: `ok` may be true there, and its `assessment` calls the check weak.
