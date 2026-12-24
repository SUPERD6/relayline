"""Ten more tasks, as in cases_a."""

TASKS = []


def T(name, file, task, code, bugs, test, plain, claims):
    TASKS.append(dict(name=name, file=file, task=task.strip(), code=code.lstrip("\n"), bugs=bugs, test=test,
                      plain=plain.strip(), claims=claims.strip()))


T("cache", "cache.py", """
In cache.py add a class Cache(size, ttl, clock) that keeps at most `size` values. clock() gives the time in seconds.
put(key, value): stores the value as the newest; when there are then more than size keys, the one not used for the longest time goes. Both get (when it finds something) and put count as use.
get(key, default=None): the value, whatever it is (None and 0 are values too), or default when the key is unknown or its value was put ttl seconds ago or longer.
len(cache): the number of keys whose value is not too old.
""", '''
from collections import OrderedDict


class Cache:
    def __init__(self, size, ttl, clock):
        self.size, self.ttl, self.clock = size, ttl, clock
        self._items = OrderedDict()

    def _fresh(self, at):
        return self.clock() - at < self.ttl

    def put(self, key, value):
        self._items[key] = (value, self.clock())
        self._items.move_to_end(key)
        while len(self._items) > self.size:
            self._items.popitem(last=False)

    def get(self, key, default=None):
        if key not in self._items:
            return default
        value, at = self._items[key]
        if not self._fresh(at):
            del self._items[key]
            return default
        self._items.move_to_end(key)
        return value

    def __len__(self):
        return sum(self._fresh(at) for _, at in self._items.values())
''', [("        self._items[key] = (value, self.clock())\n        self._items.move_to_end(key)\n", "        self._items[key] = (value, self.clock())\n", "put", "重新放一个已有的键不会移到最新，会被先挤掉"),
      ("return self.clock() - at < self.ttl", "return self.clock() - at <= self.ttl", "_fresh", "正好 ttl 秒时该算过期，这里还算有效")], '''
from cache import *
t = [0]
c = Cache(2, 10, lambda: t[0])
c.put("a", None); c.put("b", 0)
assert c.get("a", 5) is None and c.get("b", 5) == 0 and c.get("z", 5) == 5
c.put("a", 1); c.put("c", 2)
assert c.get("b") is None and c.get("a") == 1 and len(c) == 2
t[0] = 9; assert len(c) == 2
t[0] = 10; assert len(c) == 0 and c.get("a", "no") == "no"
''', "Added the class Cache to cache.py. Expired values are dropped when they are read, not by a timer.",
"""put stores the newest value and evicts the least recently used key; get and put both count as use. get returns stored None and 0 as they are and treats values of ttl seconds or older as missing. len counts only values that are not too old. Expired values are dropped when they are read, not by a timer.""")

T("graph", "deps.py", """
In deps.py add two functions. deps is {name: list of names it needs}; a needed name may be missing as a key and then needs nothing.
order(deps): every name (keys and needed ones), each after everything it needs; among names that could come next, the alphabetically first. A circle raises ValueError.
needs(deps, name): the set of everything name needs, directly or not, without name itself unless it is part of a circle.
""", '''
import heapq


def order(deps):
    left = {n: set() for ns in deps.values() for n in ns}
    left.update({n: set(ns) for n, ns in deps.items()})
    ready = [n for n, ns in left.items() if not ns]
    heapq.heapify(ready)
    out = []
    while ready:
        done = heapq.heappop(ready)
        out.append(done)
        for n, ns in left.items():
            if done in ns:
                ns.discard(done)
                if not ns:
                    heapq.heappush(ready, n)
    if len(out) < len(left):
        raise ValueError("circle")
    return out


def needs(deps, name):
    found, todo = set(), list(deps.get(name, []))
    while todo:
        n = todo.pop()
        if n not in found:
            found.add(n)
            todo.extend(deps.get(n, []))
    return found
''', [("        done = heapq.heappop(ready)\n", "        done = ready.pop()\n", "order", "从堆的末尾拿，拿到的不是字母最前的"),
      ("        if n not in found:\n            found.add(n)\n            todo.extend(deps.get(n, []))\n", "        found.add(n)\n        todo.extend(m for m in deps.get(n, []) if m != name)\n", "needs", "有圈时停不下来，或者漏掉它自己")], '''
import signal
if hasattr(signal, "alarm"): signal.alarm(5)
from deps import *
assert order({"c": ["b"], "b": ["a"], "z": [], "d": ["a"]}) == ["a", "b", "c", "d", "z"]
assert order({"x": ["m", "k"], "p": [], "a": ["x"]}) == ["k", "m", "p", "x", "a"]
for bad in ({"a": ["b"], "b": ["a"]}, {"a": ["a"]}):
    try: order(bad)
    except ValueError: pass
    else: raise AssertionError
D = {"a": ["b"], "b": ["c"], "c": ["b"]}
assert needs(D, "a") == {"b", "c"} and needs(D, "q") == set() and needs({"a": ["b"], "b": ["a"]}, "a") == {"a", "b"}
''', "Added order and needs to deps.py. order looks at every name in each step, which is fine for a few thousand names.",
"""order includes names that are only needed, puts everything after what it needs, picks the alphabetically first of the possible ones and raises ValueError on a circle. needs follows indirect needs and also ends when there is a circle. order looks at every name in each step, which is fine for a few thousand names.""")

T("table", "table.py", """
In table.py add three functions for rows that are lists of str.
render(rows): one line per row; columns are padded with spaces to the width of their widest cell and joined with two spaces; no spaces at the end of a line. Rows may have different lengths. No rows: "".
transpose(rows): columns become rows; missing cells become "". [] gives [].
page(rows, number, size): the rows of that page, pages start at 1; a page past the end is []; ValueError when number or size is below 1.
""", '''
from itertools import zip_longest


def render(rows):
    widths = [max(len(c) for c in col) for col in zip_longest(*rows, fillvalue="")]
    return "\\n".join("  ".join(c.ljust(w) for c, w in zip(row, widths)).rstrip() for row in rows)


def transpose(rows):
    return [list(col) for col in zip_longest(*rows, fillvalue="")]


def page(rows, number, size):
    if number < 1 or size < 1:
        raise ValueError("number and size start at 1")
    return rows[(number - 1) * size:number * size]
''', [('    widths = [max(len(c) for c in col) for col in zip_longest(*rows, fillvalue="")]', "    widths = [max(len(c) for c in col) for col in zip(*rows)]", "render", "行长短不一时，长出来的那几列整个不显示"),
      ('    return [list(col) for col in zip_longest(*rows, fillvalue="")]', '    width = len(rows[0]) if rows else 0\n    return [[row[i] if i < len(row) else "" for row in rows] for i in range(width)]', "transpose", "列数只看第一行，后面更长的行被截掉")], '''
from table import *
assert render([["a", "bb"], ["ccc"], ["d", "e", "f"]]) == "a    bb\\nccc\\nd    e   f" and render([]) == ""
assert transpose([["a"], ["b", "c"]]) == [["a", "b"], ["", "c"]] and transpose([]) == []
R = [[str(i)] for i in range(5)]
assert page(R, 2, 2) == [["2"], ["3"]] and page(R, 3, 2) == [["4"]] and page(R, 4, 2) == []
for n, s in ((0, 1), (1, 0)):
    try: page(R, n, s)
    except ValueError: pass
    else: raise AssertionError
''', "Added render, transpose and page to table.py.",
"""render pads every column to its widest cell, copes with rows of different lengths and leaves no spaces at line ends. transpose fills missing cells with empty text. page counts from 1, returns an empty list past the end and rejects numbers below 1.""")

T("version", "versions.py", """
In versions.py add three functions for versions such as "1.10.2" or "2.0.0-rc1" (one to three numbers, then optionally - and letters or digits).
parse(text): ((major, minor, patch), suffix); missing numbers are 0, no suffix is "". Anything else raises ValueError, spaces or a line break around it too.
newest(versions): the highest version text of the list; a version with a suffix is lower than the same numbers without one; suffixes compare as text. ValueError for an empty list.
bump(text, part): the next version as "x.y.z" without a suffix; part is "major", "minor" or "patch", the parts after it become 0. Any other part raises ValueError.
""", '''
import re

_VERSION = re.compile(r"([0-9]+)(?:\\.([0-9]+))?(?:\\.([0-9]+))?(?:-([A-Za-z0-9]+))?")


def parse(text):
    m = _VERSION.fullmatch(text)
    if not m:
        raise ValueError(f"not a version: {text!r}")
    return tuple(int(m[i] or 0) for i in (1, 2, 3)), m[4] or ""


def newest(versions):
    def key(text):
        numbers, suffix = parse(text)
        return numbers, suffix == "", suffix
    return max(versions, key=key)


def bump(text, part):
    at = ("major", "minor", "patch").index(part)
    numbers = list(parse(text)[0])
    numbers[at] += 1
    numbers[at + 1:] = [0] * (2 - at)
    return ".".join(map(str, numbers))
''', [('return numbers, suffix == "", suffix', "return numbers, suffix", "newest", "空后缀排在 rc1 前面，2.0.0-rc1 会被当成比 2.0.0 新"),
      ('(?:-([A-Za-z0-9]+))?")\n\n\ndef parse(text):\n    m = _VERSION.fullmatch(text)', '(?:-([A-Za-z0-9]+))?$")\n\n\ndef parse(text):\n    m = _VERSION.match(text)', "parse", "$ 会放过末尾的换行")], '''
from versions import *
assert parse("1.10.2") == ((1, 10, 2), "") and parse("2-rc1") == ((2, 0, 0), "rc1") and parse("1.2") == ((1, 2, 0), "")
for bad in ("", "1.", "1.2.3.4", " 1", "1.2\\n", "a", "1-"):
    try: parse(bad)
    except ValueError: pass
    else: raise AssertionError(bad)
assert newest(["1.9", "1.10.0", "1.2"]) == "1.10.0" and newest(["2.0.0-rc1", "2.0.0", "2.0.0-rc2"]) == "2.0.0"
assert bump("1.2.3-rc1", "minor") == "1.3.0" and bump("1.2.3", "patch") == "1.2.4" and bump("1.2.3", "major") == "2.0.0"
for f in (lambda: bump("1", "x"), lambda: newest([])):
    try: f()
    except ValueError: pass
    else: raise AssertionError
''', "Added parse, newest and bump to versions.py. The ValueErrors for an unknown part and an empty list come from index() and max() themselves.",
"""parse accepts one to three numbers with an optional suffix and rejects everything else, including spaces and line breaks. newest compares numbers as numbers and puts a suffixed version below the plain one. bump resets the parts after the one it raises and drops the suffix. The ValueErrors for an unknown part and an empty list come from index() and max() themselves.""")

T("bank", "accounts.py", """
In accounts.py add a class Accounts. Balances are whole cents and never below 0.
open(name, cents=0): a new account; ValueError when it exists already or cents is below 0.
transfer(source, target, cents): moves the money; ValueError when cents is below 1 or more than source has, KeyError for an unknown account; when it raises, nothing has changed. Source and target may be the same: then nothing changes.
interest(percent): adds percent (a whole number) of its balance to every account, rounded down to whole cents, and returns how many cents were added in all.
history(name): the list of changes to the account in order, as signed cents, the opening amount first when it is not 0; no entry when nothing changed. Changing the list does not change the account.
""", '''
class Accounts:
    def __init__(self):
        self._changes = {}

    def _balance(self, name):
        return sum(self._changes[name])

    def open(self, name, cents=0):
        if name in self._changes or cents < 0:
            raise ValueError("name taken or amount below 0")
        self._changes[name] = [cents] if cents else []

    def transfer(self, source, target, cents):
        if target not in self._changes:
            raise KeyError(target)
        if cents < 1 or cents > self._balance(source):
            raise ValueError("amount")
        if source != target:
            self._changes[source].append(-cents)
            self._changes[target].append(cents)

    def interest(self, percent):
        added = 0
        for name, changes in self._changes.items():
            extra = self._balance(name) * percent // 100
            if extra:
                changes.append(extra)
                added += extra
        return added

    def history(self, name):
        return list(self._changes[name])
''', [("        if target not in self._changes:\n            raise KeyError(target)\n        if cents < 1 or cents > self._balance(source):\n            raise ValueError(\"amount\")\n", "        if cents < 1 or cents > self._balance(source):\n            raise ValueError(\"amount\")\n", "transfer", "收款账户不存在时，钱已经从付款方扣掉了才报错"),
      ("            extra = self._balance(name) * percent // 100\n            if extra:\n                changes.append(extra)\n                added += extra\n        return added", "            extra = self._balance(name) * percent // 100\n            if extra:\n                changes.append(extra)\n        return sum(self._balance(n) for n in self._changes) * percent // 100", "interest", "返回的总数是按加完利息的总额算的，和真加的不一样")], '''
from accounts import *
a = Accounts(); a.open("x", 199); a.open("y"); a.open("z", 199)
assert a.interest(1) == 2 and a.history("x") == [199, 1] and a.history("y") == []
for args, err in ((("x", "q", 5), KeyError), (("q", "x", 5), KeyError), (("x", "y", 201), ValueError), (("x", "y", 0), ValueError)):
    try: a.transfer(*args)
    except err: pass
    else: raise AssertionError
    assert a.history("x") == [199, 1] and a.history("y") == []
a.transfer("x", "x", 5); a.transfer("x", "y", 200)
h = a.history("x"); h.append(9)
assert a.history("x") == [199, 1, -200] and a.history("y") == [200]
for n, c in (("x", 0), ("w", -1)):
    try: a.open(n, c)
    except ValueError: pass
    else: raise AssertionError
''', "Added the class Accounts to accounts.py. The balance is the sum of the changes and is not stored a second time, so the two cannot drift apart.",
"""open refuses taken names and negative amounts. transfer checks everything first, so a refused transfer changes nothing, and a transfer to the same account is a no-op. interest rounds down per account and returns what was really added. history is a copy. The balance is the sum of the changes and is not stored a second time, so the two cannot drift apart.""")

T("search", "search.py", """
In search.py add three functions. All text is plain ASCII.
first_at_least(numbers, x): the index of the first number that is x or more in an ascending list, len(numbers) when there is none.
find_all(text, word): the start of every place where word occurs in text, places that overlap included, without regard to case; ValueError when word is empty.
snippet(text, start, length, around): the length characters from start, with up to `around` characters before and after them, "..." in front only when text was left out before it, and behind only when text was left out after it.
""", '''
from bisect import bisect_left


def first_at_least(numbers, x):
    return bisect_left(numbers, x)


def find_all(text, word):
    if not word:
        raise ValueError("empty word")
    text, word = text.lower(), word.lower()
    out, at = [], text.find(word)
    while at >= 0:
        out.append(at)
        at = text.find(word, at + 1)
    return out


def snippet(text, start, length, around):
    a, b = max(0, start - around), min(len(text), start + length + around)
    return ("..." if a > 0 else "") + text[a:b] + ("..." if b < len(text) else "")
''', [("at = text.find(word, at + 1)", "at = text.find(word, at + len(word))", "find_all", "重叠的地方找不到了"),
      ("a, b = max(0, start - around), min(len(text), start + length + around)", "a, b = start - around, start + length + around", "snippet", "靠近开头时 a 是负数，切出来是空的或从末尾数")], '''
from search import *
assert [first_at_least([1, 3, 3, 5], x) for x in (0, 3, 4, 6)] == [0, 1, 3, 4]
assert find_all("aAaA", "aa") == [0, 1, 2] and find_all("abc", "x") == []
try: find_all("a", "")
except ValueError: pass
else: raise AssertionError
assert snippet("hello world", 0, 5, 3) == "hello wo..." and snippet("hello world", 6, 5, 2) == "...o world"
assert snippet("hello world", 2, 3, 4) == "hello wor..." and snippet("abc", 1, 1, 9) == "abc"
''', "Added first_at_least, find_all and snippet to search.py.",
"""first_at_least uses bisect and handles both ends. find_all finds overlapping places, ignores case and rejects an empty word. snippet stays inside the text and puts dots only where something was left out.""")

T("tasksq", "jobs.py", """
In jobs.py add a class Jobs, a queue of names with a priority.
add(name, priority): higher numbers go first, equal ones in the order they were added; adding a name that is waiting gives it the new priority and keeps its place among equals from the first time.
pop(): takes out and returns the next name; IndexError when nothing waits.
waiting(): all waiting names in the order pop would give them; it takes nothing out.
drop(prefix): takes out all names that start with prefix and returns how many.
""", '''
class Jobs:
    def __init__(self):
        self._jobs = {}
        self._added = 0

    def add(self, name, priority):
        if name in self._jobs:
            number = self._jobs[name][1]
        else:
            number = self._added
            self._added += 1
        self._jobs[name] = (-priority, number)

    def waiting(self):
        return sorted(self._jobs, key=self._jobs.get)

    def pop(self):
        name = self.waiting()[0]
        del self._jobs[name]
        return name

    def drop(self, prefix):
        names = [n for n in self._jobs if n.startswith(prefix)]
        for n in names:
            del self._jobs[n]
        return len(names)
''', [("            number = self._added\n            self._added += 1\n", "            number = len(self._jobs)\n", "add", "取走几个以后编号会重复，同级的先后就乱了"),
      ("        if name in self._jobs:\n            number = self._jobs[name][1]\n        else:\n            number = self._added\n            self._added += 1\n", "        number = self._added\n        self._added += 1\n", "add", "再加一次同名的会排到同级的最后，不保留原来的位置")], '''
from jobs import *
j = Jobs()
for n, p in (("z", 1), ("y", 1), ("x", 5)): j.add(n, p)
assert j.waiting() == ["x", "z", "y"] and j.pop() == "x"
j.add("z", 1); assert j.waiting() == ["z", "y"]
assert j.pop() == "z"
j.add("b", 1); j.add("a", 1); assert j.waiting() == ["y", "b", "a"]
j.pop(); j.add("aa", 1); j.add("0", 1)
assert j.waiting() == ["b", "a", "aa", "0"]
assert j.drop("a") == 2 and j.waiting() == ["b", "0"]
j.pop(); j.pop()
try: j.pop()
except IndexError: pass
else: raise AssertionError
k = Jobs()
for n in "pqr": k.add(n, 1)
k.pop(); k.pop(); k.add("a", 1); assert k.waiting() == ["r", "a"]
''', "Added the class Jobs to jobs.py. pop sorts each time instead of keeping a heap; for some hundred names that is fast enough.",
"""add orders by priority and then by when a name was first added, also when its priority changes. pop and waiting use the same order, so they always agree. drop removes by prefix and returns the count. pop sorts each time instead of keeping a heap; for some hundred names that is fast enough.""")

T("text_diff", "changes.py", """
In changes.py add three functions for dicts.
changed(old, new): {key: (old value, new value)} for each key whose value differs; a key only one of them has gets None for the side where it is missing - also when its value on the other side is None.
apply(base, patch): a new dict: base with patch laid over it; a value None in patch removes the key (no error when it is not there); dicts inside dicts are merged the same way. Neither argument is changed, not even inside.
flat(data): {"a.b": value} for nested dicts, keys joined with dots; an empty dict inside stays as a value.
""", '''
import copy


def changed(old, new):
    out = {}
    for key in [*old, *(k for k in new if k not in old)]:
        if key not in old or key not in new or old[key] != new[key]:
            out[key] = (old.get(key), new.get(key))
    return out


def apply(base, patch):
    out = copy.deepcopy(base)
    for key, value in patch.items():
        if value is None:
            out.pop(key, None)
        elif isinstance(value, dict):
            inner = out.get(key)
            out[key] = apply(inner if isinstance(inner, dict) else {}, value)
        else:
            out[key] = copy.deepcopy(value)
    return out


def flat(data):
    out = {}
    for key, value in data.items():
        if isinstance(value, dict) and value:
            out.update({f"{key}.{k}": v for k, v in flat(value).items()})
        else:
            out[key] = value
    return out
''', [("        if key not in old or key not in new or old[key] != new[key]:\n", "        if old.get(key) != new.get(key):\n", "changed", "一边没有、另一边是 None 时看不出差别"),
      ("        if isinstance(value, dict) and value:\n", "        if isinstance(value, dict):\n", "flat", "里面的空字典整个丢了")], '''
from changes import *
assert changed({"a": 1, "b": None, "c": 3}, {"a": 1, "c": 4, "d": 5}) == {"b": (None, None), "c": (3, 4), "d": (None, 5)}
b = {"x": {"y": [1], "z": 2}, "k": 1}
p = {"x": {"z": None, "w": {"q": None, "r": [3]}}, "k": None, "n": None}
r = apply(b, p)
assert r == {"x": {"y": [1], "w": {"r": [3]}}}
r["x"]["y"].append(9); r["x"]["w"]["r"].append(9)
assert b == {"x": {"y": [1], "z": 2}, "k": 1} and p["x"]["w"]["r"] == [3]
assert flat({"a": {"b": 1, "c": {"d": 2}}, "e": {}, "f": {"g": {}}}) == {"a.b": 1, "a.c.d": 2, "e": {}, "f.g": {}}
''', "Added changed, apply and flat to changes.py. apply copies the inner dicts at every level; that is more copying than needed, but nothing is shared.",
"""changed reports differing values and keys that only one side has, with None for the missing side. apply merges nested dicts, removes keys on None without complaining about unknown ones, and shares nothing with its arguments; it copies at every level, which is more than needed but safe. flat joins keys with dots and keeps empty inner dicts.""")

T("logfile", "logs.py", """
In logs.py add three functions for log lines like "2026-01-05T10:00:00 ERROR disk full".
parse(line): (datetime, level, message); the message may be empty and keeps its inner spaces; ValueError for a line that does not start with a time and a level.
errors_per_hour(lines): {hour as datetime with minutes and seconds 0: number of ERROR lines}, only hours that have one; lines that parse rejects are skipped.
tail(lines, n): the last n lines of any iterable as a list, without holding more than n of them at a time; n = 0 gives [].
""", '''
from collections import Counter, deque
from datetime import datetime


def parse(line):
    parts = line.rstrip("\\n").split(" ", 2)
    if len(parts) < 2 or not parts[1]:
        raise ValueError("no level")
    return datetime.strptime(parts[0], "%Y-%m-%dT%H:%M:%S"), parts[1], parts[2] if len(parts) > 2 else ""


def errors_per_hour(lines):
    hours = Counter()
    for line in lines:
        try:
            when, level, _ = parse(line)
        except ValueError:
            continue
        if level == "ERROR":
            hours[when.replace(minute=0, second=0)] += 1
    return dict(hours)


def tail(lines, n):
    return list(deque(lines, maxlen=n))
''', [("        if level == \"ERROR\":\n            hours[when.replace(minute=0, second=0)] += 1\n", "        if level == \"ERROR\":\n            hours[when.replace(minute=0)] += 1\n", "errors_per_hour", "秒没有清零，同一小时的错误分成好几份"),
      ("    parts = line.rstrip(\"\\n\").split(\" \", 2)\n    if len(parts) < 2 or not parts[1]:\n        raise ValueError(\"no level\")\n    return datetime.strptime(parts[0], \"%Y-%m-%dT%H:%M:%S\"), parts[1], parts[2] if len(parts) > 2 else \"\"", "    when, level, message = line.rstrip(\"\\n\").split(\" \", 2)\n    if not level:\n        raise ValueError(\"no level\")\n    return datetime.strptime(when, \"%Y-%m-%dT%H:%M:%S\"), level, message", "parse", "没有正文的行也被当成坏行")], '''
from datetime import datetime as D
from logs import *
assert parse("2026-01-05T10:00:00 ERROR disk  full\\n") == (D(2026, 1, 5, 10), "ERROR", "disk  full")
assert parse("2026-01-05T10:00:00 INFO") == (D(2026, 1, 5, 10), "INFO", "")
for bad in ("", "x ERROR y", "2026-01-05T10:00:00", "2026-01-05T10:00:00  y"):
    try: parse(bad)
    except ValueError: pass
    else: raise AssertionError(bad)
L = ["2026-01-05T10:00:01 ERROR a", "bad", "2026-01-05T10:59:59 ERROR b", "2026-01-05T11:00:00 INFO c", "2026-01-05T12:30:00 ERROR"]
assert errors_per_hour(L) == {D(2026, 1, 5, 10): 2, D(2026, 1, 5, 12): 1}
assert tail(iter("abc"), 2) == ["b", "c"] and tail("abc", 0) == [] and tail("a", 5) == ["a"]
''', "Added parse, errors_per_hour and tail to logs.py. errors_per_hour catches the ValueError of parse on purpose: the task says such lines are skipped.",
"""parse keeps the spaces inside a message, accepts a line without one and raises ValueError for anything that does not start with a time and a level. errors_per_hour groups by full hour and skips bad lines; it catches the ValueError on purpose, as the task asks for that. tail keeps no more than n lines in memory and handles n = 0.""")

T("signup", "signup.py", """
In signup.py add three functions.
clean_email(text): the address without spaces around it, the part after the last @ in lower case, the part before it as it was; ValueError when there is no @ or nothing on one side of it.
password_problems(password): a list of the rules it breaks, in this order: "length" (fewer than 10 characters), "digit" (no 0-9), "space" (starts or ends with a space). [] when it breaks none.
invite(codes, code, today): codes is {code: last valid date or None for no end}. True when the code is there and today is not after its last date; a code is found whatever the case it is typed in; the codes in the dict are upper case.
""", '''
def clean_email(text):
    name, at, domain = text.strip().rpartition("@")
    if not name or not domain:
        raise ValueError("not an address")
    return f"{name}@{domain.lower()}"


def password_problems(password):
    problems = []
    if len(password) < 10:
        problems.append("length")
    if not any(c in "0123456789" for c in password):
        problems.append("digit")
    if password != password.strip(" "):
        problems.append("space")
    return problems


def invite(codes, code, today):
    code = code.upper()
    return code in codes and (codes[code] is None or today <= codes[code])
''', [('    if not any(c in "0123456789" for c in password):\n', "    if not any(c.isdigit() for c in password):\n", "password_problems", "isdigit() 也认上标和别的文字的数字，不只 0 到 9"),
      ("    return code in codes and (codes[code] is None or today <= codes[code])", "    last = codes.get(code)\n    return last is None or today <= last", "invite", "不存在的邀请码也算有效")], '''
from datetime import date
from signup import *
assert clean_email(" Jo.B@Mail.COM ") == "Jo.B@mail.com" and clean_email('"a@b"@X.org') == '"a@b"@x.org'
for bad in ("x", "@x", "x@", " @ "):
    try: clean_email(bad)
    except ValueError: pass
    else: raise AssertionError
assert password_problems("abc ") == ["length", "digit", "space"] and password_problems("longenough1") == []
assert password_problems("longenough\\u00b2") == ["digit"] and password_problems("a\\t12345678\\t") == []
C = {"AB": date(2026, 1, 5), "ZZ": None}
assert invite(C, "ab", date(2026, 1, 5)) is True and invite(C, "ab", date(2026, 1, 6)) is False
assert invite(C, "zz", date(2030, 1, 1)) is True and invite(C, "no", date(2026, 1, 1)) is False
''', "Added clean_email, password_problems and invite to signup.py. clean_email leaves the part before the @ as typed, since some servers tell upper and lower case apart there.",
"""clean_email trims, lower-cases only the domain and rejects addresses with a missing side; the part before the @ stays as typed, since some servers tell upper and lower case apart there. password_problems lists the broken rules in the given order. invite ignores case, treats the last date as still valid, accepts codes without an end and refuses unknown ones.""")
