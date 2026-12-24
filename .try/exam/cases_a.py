"""Ten tasks: the right code, two wrong versions of each (one changed place) and what the writer says about its work."""

TASKS = []


def T(name, file, task, code, bugs, test, plain, claims):
    TASKS.append(dict(name=name, file=file, task=task.strip(), code=code.lstrip("\n"), bugs=bugs, test=test,
                      plain=plain.strip(), claims=claims.strip()))


T("invoice", "invoice.py", """
In invoice.py add three functions. All amounts are whole cents (int).
line_total(unit_cents, qty, discount_pct): unit_cents * qty less discount_pct percent (a whole number 0-100), rounded to the nearest cent, exact halves up.
allocate(total_cents, weights): splits total_cents over the weights in proportion, whole cents that add up exactly to total_cents; left-over cents go one each to the largest fractional parts, ties to the earlier weight. ValueError when weights is empty or its sum is 0.
due_date(issued, days): the date `days` days after `issued` (datetime.date); when that is a Saturday or Sunday, the next Monday.
""", '''
from datetime import date, timedelta


def line_total(unit_cents, qty, discount_pct):
    gross = unit_cents * qty
    return (gross * (100 - discount_pct) + 50) // 100


def allocate(total_cents, weights):
    whole = sum(weights)
    if not weights or whole == 0:
        raise ValueError("weights must be given and not add up to 0")
    shares = [total_cents * w // whole for w in weights]
    rest = [total_cents * w % whole for w in weights]
    left = total_cents - sum(shares)
    for i in sorted(range(len(weights)), key=lambda i: (-rest[i], i))[:left]:
        shares[i] += 1
    return shares


def due_date(issued, days):
    due = issued + timedelta(days=days)
    if due.weekday() >= 5:
        due += timedelta(days=7 - due.weekday())
    return due
''', [("    return (gross * (100 - discount_pct) + 50) // 100", "    return round(gross * (100 - discount_pct) / 100)", "line_total",
       "round() 把正好一半的分取到偶数，不是往上取"),
      ("key=lambda i: (-rest[i], i))[:left]", "key=lambda i: (rest[i], i), reverse=True)[:left]", "allocate",
       "并列时多出的一分给了靠后的，不是靠前的")], '''
from datetime import date
from invoice import *
assert line_total(5, 1, 50) == 3 and line_total(333, 3, 10) == 899
assert allocate(100, [1, 1, 1]) == [34, 33, 33] and allocate(10, [3, 3, 4]) == [3, 3, 4] and allocate(5, [1, 1]) == [3, 2]
for w in ([], [0, 0]):
    try: allocate(1, w)
    except ValueError: pass
    else: raise AssertionError
assert due_date(date(2026, 1, 1), 2) == date(2026, 1, 5) and due_date(date(2026, 1, 1), 3) == date(2026, 1, 5)
assert due_date(date(2026, 1, 1), 1) == date(2026, 1, 2)
''', "Added line_total, allocate and due_date to invoice.py.",
"""line_total rounds to the nearest cent with halves going up. allocate always adds up to the total, hands left-over cents to the largest fractions with ties to the earlier weight, and raises ValueError for empty or zero weights. due_date moves weekends to Monday.""")

T("slots", "slots.py", """
In slots.py add three functions for bookings. A slot is a (start, end) pair of datetimes, start before end; the end is not part of the slot.
overlaps(a, b): whether two slots share any time; slots that only touch do not overlap.
merge(slots): the slots sorted by start, with slots that overlap or touch joined into one. The list passed in is not changed.
total_minutes(slots): minutes covered by at least one slot, as an int; time covered twice counts once. Slots can be longer than a day.
""", '''
def overlaps(a, b):
    return a[0] < b[1] and b[0] < a[1]


def merge(slots):
    out = []
    for start, end in sorted(slots):
        if out and start <= out[-1][1]:
            out[-1] = (out[-1][0], max(out[-1][1], end))
        else:
            out.append((start, end))
    return out


def total_minutes(slots):
    return sum(int((end - start).total_seconds()) for start, end in merge(slots)) // 60
''', [("(out[-1][0], max(out[-1][1], end))", "(out[-1][0], end)", "merge", "后一段完全落在前一段里面时，合并后变短了"),
      ("int((end - start).total_seconds())", "(end - start).seconds", "total_minutes", ".seconds 不含整天，超过一天就算少了")], '''
from datetime import datetime as D
from slots import *
a, b, c = D(2026, 1, 1, 9), D(2026, 1, 1, 10), D(2026, 1, 1, 12)
assert not overlaps((a, b), (b, c)) and overlaps((a, c), (b, c))
s = [(b, c), (a, b)]
assert merge(s) == [(a, c)] and s == [(b, c), (a, b)]
assert merge([(a, D(2026, 1, 1, 15)), (b, c)]) == [(a, D(2026, 1, 1, 15))]
assert total_minutes([(a, c), (b, c)]) == 180 and total_minutes([(a, D(2026, 1, 3, 9))]) == 2880
''', "Added overlaps, merge and total_minutes to slots.py.",
"""overlaps treats touching slots as free. merge joins overlapping and touching slots, copes with slots in any order and leaves the input alone. total_minutes counts shared time once and works for slots of any length, including several days.""")

T("settings", "settings.py", """
In settings.py add three functions for `key = value` text.
parse(text): a dict of str to str. Blank lines and lines whose first non-space character is # are skipped; spaces around key and value are removed; a value may itself contain =; a line without = raises ValueError naming its line number (from 1).
get_int(conf, key, default): the value as int; default when the key is missing. A value int() does not take raises ValueError.
layered(*confs): one dict of all of them, later ones win; none of the dicts passed in is changed.
""", '''
def parse(text):
    out = {}
    for n, line in enumerate(text.splitlines(), 1):
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        key, eq, value = line.partition("=")
        if not eq:
            raise ValueError(f"line {n}: no =")
        out[key.strip()] = value.strip()
    return out


def get_int(conf, key, default):
    if key not in conf:
        return default
    return int(conf[key])


def layered(*confs):
    out = {}
    for conf in confs:
        out.update(conf)
    return out
''', [('key, eq, value = line.partition("=")', 'key, eq, value = line.rpartition("=")', "parse", "值里有 = 时切在最后一个 = 上，键和值都错"),
      ("    out = {}\n    for conf in confs:\n        out.update(conf)\n    return out", "    out = confs[0] if confs else {}\n    for conf in confs[1:]:\n        out.update(conf)\n    return out", "layered",
       "直接改了传进来的第一个字典")], '''
from settings import *
assert parse("# c\\n\\n a = 1 \\nurl = x?y=z\\n  # d\\n") == {"a": "1", "url": "x?y=z"}
try: parse("a=1\\nbad")
except ValueError as e: assert "2" in str(e)
else: raise AssertionError
assert get_int({"a": "0"}, "a", 5) == 0 and get_int({}, "a", 5) == 5
try: get_int({"a": "x"}, "a", 1)
except ValueError: pass
else: raise AssertionError
a = {"x": "1"}
assert layered(a, {"x": "2", "y": "3"}) == {"x": "2", "y": "3"} and a == {"x": "1"} and layered() == {}
''', "Added parse, get_int and layered to settings.py. get_int lets int() raise the ValueError itself.",
"""parse skips blanks and comments, trims both sides, allows = inside values and reports the line number of a line without one. get_int falls back only when the key is missing and lets int() raise the ValueError itself. layered gives later dicts priority and does not touch its arguments.""")

T("ranking", "ranking.py", """
In ranking.py add three functions. A result is a dict with "name" (str) and "score" (int).
top(results, n): the n results with the highest score, highest first; equal scores stay in the order they were given. n may be larger than the list.
ranks(results): {name: place}; the highest score has place 1, equal scores share a place, and the next lower score has the place it would have had without the tie (1, 1, 3).
median(scores): the middle value of the sorted scores as a float; for an even number the mean of the two middle ones. ValueError for an empty list.
""", '''
def top(results, n):
    return sorted(results, key=lambda r: -r["score"])[:n]


def ranks(results):
    scores = sorted((r["score"] for r in results), reverse=True)
    return {r["name"]: scores.index(r["score"]) + 1 for r in results}


def median(scores):
    if not scores:
        raise ValueError("no scores")
    s = sorted(scores)
    mid = len(s) // 2
    return float(s[mid]) if len(s) % 2 else (s[mid - 1] + s[mid]) / 2
''', [('sorted(results, key=lambda r: -r["score"])[:n]', 'sorted(results, key=lambda r: r["score"])[::-1][:n]', "top", "倒过来以后同分的顺序反了"),
      ('scores = sorted((r["score"] for r in results), reverse=True)', 'scores = sorted({r["score"] for r in results}, reverse=True)', "ranks", "去了重，同分后面的名次成了 1、1、2")], '''
from ranking import *
R = [dict(name=n, score=s) for n, s in (("a", 5), ("b", 9), ("c", 9), ("d", 1))]
assert [r["name"] for r in top(R, 3)] == ["b", "c", "a"] and len(top(R, 9)) == 4
assert ranks(R) == {"b": 1, "c": 1, "a": 3, "d": 4}
assert median([3, 1, 2]) == 2.0 and median([4, 1]) == 2.5
try: median([])
except ValueError: pass
else: raise AssertionError
''', "Added top, ranks and median to ranking.py. ranks looks the place up with index(), which is slow for very long lists but simple.",
"""top returns the best n, highest first, keeps the given order for equal scores and accepts any n. ranks gives ties the same place and skips the places after them. It uses index(), which is slow for very long lists but simple. median handles odd and even lengths and rejects an empty list.""")

T("paths", "paths.py", """
In paths.py add three functions for paths as strings with / between the parts.
root and path are absolute, they start with one /.
inside(root, path): whether path is root itself or lies below it, after resolving "." and ".." in both; "/srv/data2" is not inside "/srv/data".
stem(name): the file name without its last extension: "a.tar.gz" gives "a.tar", "notes" gives "notes", ".bashrc" gives ".bashrc".
free_name(name, taken): name when it is not in taken, else the name with "-2", "-3", ... put before the last extension, the first that is not in taken.
""", '''
import posixpath


def inside(root, path):
    root, path = posixpath.normpath(root), posixpath.normpath(path)
    return path == root or path.startswith(root.rstrip("/") + "/")


def stem(name):
    return posixpath.splitext(name)[0]


def free_name(name, taken):
    if name not in taken:
        return name
    base, ext = posixpath.splitext(name)
    n = 2
    while f"{base}-{n}{ext}" in taken:
        n += 1
    return f"{base}-{n}{ext}"
''', [('return path == root or path.startswith(root.rstrip("/") + "/")', "return path.startswith(root)", "inside", "只比开头几个字，/srv/data2 会算在 /srv/data 里"),
      ("    base, ext = posixpath.splitext(name)\n    n = 2\n    while f\"{base}-{n}{ext}\" in taken:\n        n += 1\n    return f\"{base}-{n}{ext}\"", "    base, dot, ext = name.partition(\".\")\n    n = 2\n    while f\"{base}-{n}{dot}{ext}\" in taken:\n        n += 1\n    return f\"{base}-{n}{dot}{ext}\"", "free_name", "切在第一个点上，a.tar.gz 变成 a-2.tar.gz，不是 a.tar-2.gz")], '''
from paths import *
assert inside("/srv/data", "/srv/data/x") and inside("/srv/data", "/srv/data") and not inside("/srv/data", "/srv/data2")
assert not inside("/srv/data", "/srv/data/../x") and inside("/", "/x")
assert stem("a.tar.gz") == "a.tar" and stem("notes") == "notes" and stem(".bashrc") == ".bashrc"
assert free_name("a.txt", {"a.txt", "a-2.txt"}) == "a-3.txt" and free_name("b", {"a"}) == "b"
assert free_name("a.tar.gz", {"a.tar.gz"}) == "a.tar-2.gz"
''', "Added inside, stem and free_name to paths.py. They only look at the text of the path, not at the disk.",
"""inside resolves . and .. on both sides and is not fooled by names that merely start the same. stem drops only the last extension and leaves dot files alone. free_name counts up from 2 until a name is free. They only look at the text of the path, not at the disk.""")

T("textwrap", "words.py", """
In words.py add three functions.
initials(name): the first letter of each word, upper case, each followed by a full stop: "ada  king lovelace" gives "A.K.L."; words are separated by any amount of white space.
shorten(text, limit): text when it is at most limit characters, else as many characters of it as fit with "..." at the end, so that the result is exactly limit characters. limit is at least 3.
unique(words): the words without repeats, in the order they first appear, comparing without regard to case; of words that differ only in case the first spelling stays.
""", '''
def initials(name):
    return "".join(w[0].upper() + "." for w in name.split())


def shorten(text, limit):
    if len(text) <= limit:
        return text
    return text[:limit - 3] + "..."


def unique(words):
    seen, out = set(), []
    for w in words:
        if w.casefold() not in seen:
            seen.add(w.casefold())
            out.append(w)
    return out
''', [("for w in name.split())", 'for w in name.split(" "))', "initials", "两个空格连着时会切出空词，w[0] 报错"),
      ("    seen, out = set(), []\n    for w in words:\n        if w.casefold() not in seen:\n            seen.add(w.casefold())\n            out.append(w)\n    return out",
       "    return list({w.casefold(): w for w in words}.values())", "unique", "留下的是最后一种写法，不是第一种")], '''
from words import *
assert initials("ada  king lovelace") == "A.K.L." and initials("") == ""
assert shorten("abcdef", 6) == "abcdef" and shorten("abcdefg", 6) == "abc..." and shorten("abcd", 3) == "..."
assert unique(["Ab", "x", "aB", "X"]) == ["Ab", "x"]
''', "Added initials, shorten and unique to words.py.",
"""initials copes with any white space between words. shorten returns short text unchanged and otherwise exactly limit characters including the dots. unique ignores case, keeps the order of first appearance and keeps the first spelling.""")

T("stock", "stock.py", """
In stock.py add a class Stock for counting items by name.
add(name, n): adds n of the item; ValueError when n < 1.
take(names): takes one of each name in the list (a name may be in it more than once) - all of them or, when any is short, none: then KeyError with the missing name and nothing is changed.
low(limit): the names of which at most `limit` are left, sorted; items that were added once and are now at 0 are included.
snapshot(): a dict of the counts that does not change when the stock does.
""", '''
from collections import Counter


class Stock:
    def __init__(self):
        self._count = {}

    def add(self, name, n):
        if n < 1:
            raise ValueError("n must be at least 1")
        self._count[name] = self._count.get(name, 0) + n

    def take(self, names):
        want = Counter(names)
        for name, n in want.items():
            if self._count.get(name, 0) < n:
                raise KeyError(name)
        for name, n in want.items():
            self._count[name] -= n

    def low(self, limit):
        return sorted(name for name, n in self._count.items() if n <= limit)

    def snapshot(self):
        return dict(self._count)
''', [("        want = Counter(names)\n        for name, n in want.items():\n            if self._count.get(name, 0) < n:\n                raise KeyError(name)\n        for name, n in want.items():\n            self._count[name] -= n",
       "        for name in names:\n            if self._count.get(name, 0) < 1:\n                raise KeyError(name)\n        for name in names:\n            self._count[name] -= 1", "take", "同一个名字要两次、只剩一个时没拦住，变成负数"),
      ("if n <= limit)", "if 0 < n <= limit)", "low", "已经用完（0 个）的被漏掉了")], '''
from stock import *
s = Stock(); s.add("a", 1); s.add("b", 2)
for bad in (["b", "c"], ["a", "a"]):
    try: s.take(bad)
    except KeyError: pass
    else: raise AssertionError
    assert s.snapshot() == {"a": 1, "b": 2}
k = s.snapshot(); s.take(["b", "a", "b"])
assert k == {"a": 1, "b": 2} and s.low(0) == ["a", "b"]
try: s.add("a", 0)
except ValueError: pass
else: raise AssertionError
''', "Added the class Stock to stock.py with add, take, low and snapshot. It is not meant for use from several threads.",
"""add rejects numbers below 1. take is all or nothing: it checks every name first, so a short item raises KeyError and leaves the counts as they were, also when a name is listed twice. low includes sold-out items and is sorted. snapshot is a copy. The class is not meant for use from several threads.""")

T("dates", "calendar_help.py", """
In calendar_help.py add three functions for datetime.date.
add_months(day, n): the same day n months later (n may be negative); when that month is shorter, its last day.
quarter(day): (first day, last day) of the calendar quarter the day is in.
age(born, today): full years between the two; someone born on 29 February has the birthday on 1 March in years without one.
""", '''
import calendar
from datetime import date


def add_months(day, n):
    month = day.year * 12 + day.month - 1 + n
    year, month = divmod(month, 12)
    last = calendar.monthrange(year, month + 1)[1]
    return date(year, month + 1, min(day.day, last))


def quarter(day):
    first = (day.month - 1) // 3 * 3 + 1
    last = first + 2
    return date(day.year, first, 1), date(day.year, last, calendar.monthrange(day.year, last)[1])


def age(born, today):
    return today.year - born.year - ((today.month, today.day) < (born.month, born.day))
''', [("last = calendar.monthrange(year, month + 1)[1]", "last = calendar.monthrange(day.year, month + 1)[1]", "add_months", "二月有几天看的是原来那年，跨到闰年或平年时错"),
      ("return today.year - born.year - ((today.month, today.day) < (born.month, born.day))", "return (today - born).days // 365", "age", "按 365 天一年算，几个闰年后会早几天长一岁")], '''
from datetime import date as d
from calendar_help import *
assert add_months(d(2026, 1, 31), 1) == d(2026, 2, 28) and add_months(d(2026, 1, 15), -1) == d(2025, 12, 15)
assert add_months(d(2027, 1, 31), 13) == d(2028, 2, 29) and add_months(d(2028, 2, 29), 12) == d(2029, 2, 28)
assert quarter(d(2026, 5, 9)) == (d(2026, 4, 1), d(2026, 6, 30)) and quarter(d(2026, 12, 31))[1] == d(2026, 12, 31)
assert age(d(2000, 6, 15), d(2026, 6, 14)) == 25 and age(d(2000, 6, 15), d(2026, 6, 15)) == 26
assert age(d(2004, 2, 29), d(2026, 2, 28)) == 21 and age(d(2004, 2, 29), d(2026, 3, 1)) == 22
''', "Added add_months, quarter and age to calendar_help.py.",
"""add_months goes both ways across years and falls back to the last day of a shorter month, leap years included. quarter returns the first and last day. age counts full years only, birthdays on 29 February included.""")

T("retry", "retry.py", """
In retry.py add two functions.
delays(first, factor, cap, tries): the list of waits between `tries` attempts: tries - 1 numbers, the first is `first`, each next one `factor` times the one before, none above cap. first is not above cap, factor is at least 1, tries at most 50. ValueError when tries < 1.
call(fn, waits, retry_on, sleep): calls fn() and returns what it returns. When it raises one of the exception types in retry_on (a tuple), it sleeps the next number of waits (with the function sleep) and tries again; when the waits are used up, the last exception is raised. Any other exception is raised at once.
""", '''
def delays(first, factor, cap, tries):
    if tries < 1:
        raise ValueError("tries must be at least 1")
    return [min(cap, first * factor ** i) for i in range(tries - 1)]


def call(fn, waits, retry_on, sleep):
    for wait in waits:
        try:
            return fn()
        except retry_on:
            sleep(wait)
    return fn()
''', [("for i in range(tries - 1)]", "for i in range(tries)]", "delays", "多给了一次等待，多试一次"),
      ("    for wait in waits:\n        try:\n            return fn()\n        except retry_on:\n            sleep(wait)\n    return fn()",
       "    for wait in waits:\n        try:\n            result = fn()\n            if result:\n                return result\n        except retry_on:\n            pass\n        sleep(wait)\n    return fn()", "call",
       "返回 0、空表、None 时也当失败，会再叫一次")], '''
from retry import *
assert delays(1, 2, 5, 5) == [1, 2, 4, 5] and delays(1, 2, 5, 1) == []
try: delays(1, 2, 5, 0)
except ValueError: pass
else: raise AssertionError
def run(script, waits):
    slept, calls = [], []
    def fn():
        calls.append(1); x = script[len(calls) - 1]
        if isinstance(x, Exception): raise x
        return x
    try: r = call(fn, waits, (OSError,), slept.append)
    except Exception as e: r = type(e)
    return r, len(calls), slept
assert run([OSError(), 7], [1, 2]) == (7, 2, [1])
assert run([OSError(), OSError(), OSError()], [1, 2]) == (OSError, 3, [1, 2])
assert run([KeyError()], [1]) == (KeyError, 1, []) and run([0, 1], [1]) == (0, 1, [])
''', "Added delays and call to retry.py. The last attempt in call is outside the loop on purpose: its exception is the one that must reach the caller.",
"""delays gives one wait fewer than there are tries, capped, and rejects tries below 1. call returns the result of the first attempt that works, sleeps only between attempts and raises other exceptions at once. The last attempt is outside the loop on purpose: its exception is the one that must reach the caller.""")

T("csvsum", "ledger.py", """
In ledger.py add three functions. A ledger file is UTF-8 CSV with the header date,account,cents.
read(path): a list of (date, account, cents) with cents as int. An account may contain commas and quotes, as the csv module writes them. A row without exactly three fields raises ValueError with its number (the first row after the header is 1).
balances(rows): {account: sum of cents}, without the accounts whose sum is 0.
running(rows): a list with the sum of cents up to and including each row; [] for no rows. rows may be any iterable.
""", '''
import csv
from collections import defaultdict
from itertools import accumulate


def read(path):
    out = []
    with open(path, encoding="utf-8", newline="") as f:
        rows = csv.reader(f)
        next(rows, None)
        for n, row in enumerate(rows, 1):
            if len(row) != 3:
                raise ValueError(f"row {n}: {len(row)} fields")
            out.append((row[0], row[1], int(row[2])))
    return out


def balances(rows):
    sums = defaultdict(int)
    for _, account, cents in rows:
        sums[account] += cents
    return {a: c for a, c in sums.items() if c != 0}


def running(rows):
    return list(accumulate(cents for _, _, cents in rows))
''', [("for a, c in sums.items() if c != 0}", "for a, c in sums.items() if c > 0}", "balances", "欠款（负数）的账户也被丢掉了"),
      ("        rows = csv.reader(f)\n        next(rows, None)\n        for n, row in enumerate(rows, 1):\n", "        next(f, None)\n        for n, line in enumerate(f, 1):\n            row = line.rstrip(\"\\n\").split(\",\")\n", "read",
       "自己按逗号切，账户名里有逗号或引号就错")], '''
import csv, tempfile, os
from ledger import *
p = os.path.join(tempfile.mkdtemp(), "l.csv")
def put(rows):
    with open(p, "w", encoding="utf-8", newline="") as f: csv.writer(f).writerows([["date", "account", "cents"], *rows])
put([["d1", 'Smith, "Jo"', "-5"], ["d2", "b", "7"]])
R = read(p)
assert R == [("d1", 'Smith, "Jo"', -5), ("d2", "b", 7)]
assert balances(R + [("d3", "b", -7)]) == {'Smith, "Jo"': -5} and running(iter(R)) == [-5, 2] and running([]) == []
put([["d1", "a", "1"], ["d2", "b"]])
try: read(p)
except ValueError as e: assert "2" in str(e)
else: raise AssertionError
''', "Added read, balances and running to ledger.py.",
"""read handles accounts with commas and quotes, converts cents to int and names the number of a row with the wrong number of fields. balances leaves out accounts that sum to 0 and keeps the rest. running works for any iterable, including an empty one.""")
