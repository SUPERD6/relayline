"""#904: read the JSON lines of zstd-compressed session files (Codex's rollout-*.jsonl.zst), nothing else.

usage.codex_events(compressed=True) uses it through ccx/rolloutcache.py. `iter_rollouts` hands back one
RolloutResult per file, in the order given, holding only the lines that contain one of the needles.

Two routes, same answer: Python >= 3.14 with `compression.zstd` (standard library, one file at a time), or one Node
process that decodes a batch of files as a stream (Node >= 22.15 has zlib zstd; the Node is found by
`_node`). Neither route reads a whole file into memory. docs/DESIGN.md says where they differ.

`CCX_ZSTD_DECODER=none` makes `decoder_available()` say "none" (an experimental way to switch the reading off, and
the test default in tests/conftest.py); any other value means automatic.
"""
from __future__ import annotations

import json
import os
import queue
import re
import subprocess
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, Iterator, Sequence

from .agents.codex_log import byte_matcher, escaped_marks
from .osproc import which

HEAD_BYTES = 4096            # an over-long line is only looked at through its first 4 KB
CHUNK_BYTES = 1 << 20        # one @@data block from Node is at most this big
FRAME_MAX = 4 << 20          # a block bigger than this announced by Node is not believed
POLL_S = 1.0                 # how long the reading side waits for output before looking at the clock again (Ctrl-C)
# why a result is not ok (docs/DESIGN.md): the first group is about the file itself and may be remembered;
# no_decoder and total_timeout are about this run or this machine and must not be remembered
FILE_WHY = ("truncated", "long_needle", "corrupt", "unreadable", "file_timeout", "out_limit", "crash")
RUN_WHY = ("no_decoder", "total_timeout")


@dataclass(frozen=True)
class Limits:
    """The internal limits; a test passes smaller ones."""
    max_line: int = 8 * 1024 * 1024        # a longer line is not read whole
    file_s: float = 300.0                  # one file
    total_s: float = 900.0                 # one iter_rollouts call
    out_bytes: int = 512 * 1024 * 1024     # lines kept from one file
    batch: int = 200                       # files per Node process


@dataclass
class RolloutResult:
    path: Path
    status: str                    # "ok" | "partial" | "fail"
    why: str = ""                  # "" for ok; else one of FILE_WHY / RUN_WHY
    lines: list[str] | None = None  # the lines that contain a needle (partial keeps what was read; fail has none)
    total_lines: int = 0           # lines seen (Node route: counted by Node)
    dropped_long: int = 0          # over-long lines left out without a needle in their first 4 KB

    def __post_init__(self):
        if self.lines is None:
            self.lines = []


def _py_zstd():
    """The standard library's zstd module, or None (Python < 3.14)."""
    try:
        from compression import zstd
        return zstd
    except ImportError:
        return None


def _node() -> tuple[list[str], dict] | None:
    """A Node with zlib zstd: $CCX_NODE, `node` on PATH, or the Electron that ships dsh (its launcher names it)."""
    override = os.environ.get("CCX_NODE")
    if override:
        if os.name == "nt" and not os.path.isabs(override) and not any(c in override for c in "/\\:"):
            override = which(override)        # a bare name: PATH decides, never the current directory (#727)
        return ([override], {}) if override else None
    node = which("node")
    if node:
        return [node], {}
    from .agents import find_bin
    launcher = find_bin("dsh")
    if launcher and Path(launcher).suffix.lower() == ".cmd" and Path(launcher).exists():
        m = re.search(r'"%~dp0([^"]+\.exe)"', Path(launcher).read_text(encoding="utf-8", errors="replace"))
        if m:
            exe = (Path(launcher).parent / m.group(1)).resolve()
            if exe.exists():
                return [str(exe)], {"ELECTRON_RUN_AS_NODE": "1"}
    return None


# Nodes this process has found unusable, by argv, and why. A Node says so itself when it starts (`@@nozstd <word>`):
# without zlib zstd, or when its decoder fails the built-in check of several frames. Starting no process is a rule of
# decoder_available() and describe(), so a Node is only known to be bad after the first decode has met it.
_BAD_NODES: dict[tuple, str] = {}
_GOOD_NODES: set[tuple] = set()      # Nodes that passed their start-up check in `probe_node` (a trial start, `ccx doctor`)
NOZSTD_WHY = {"missing": "it has no zlib zstd (needs Node 22.15 or newer)",
              "selfcheck": "its zstd reader did not pass ccx's built-in check (or the check hung)"}


def _bad_node() -> str:
    node = _node()
    return _BAD_NODES.get(tuple(node[0]), "") if node else ""


def decoder_available() -> str:
    """"py314", "node" or "none". Starts no process: a Node found here may still be unusable, which the first decode
    finds out (no_decoder), and from then on this process says "none" for it."""
    if os.environ.get("CCX_ZSTD_DECODER") == "none":
        return "none"
    if _py_zstd() is not None:
        return "py314"
    return "node" if _node() and not _bad_node() else "none"


def describe() -> str:
    """For `ccx doctor`: which decoder would be used."""
    kind = decoder_available()
    if kind == "none":
        bad = _bad_node()
        why = "CCX_ZSTD_DECODER=none" if os.environ.get("CCX_ZSTD_DECODER") == "none" else \
            f"Node found, but {bad}" if bad else "needs Python 3.14+ or Node 22.15+"
        return f"none ({why}; compressed Codex sessions are only counted)"
    if kind == "py314":
        return "Python standard library (compression.zstd); experimental"
    name = Path(_node()[0][0]).name
    if tuple(_node()[0]) in _GOOD_NODES:
        return f"Node ({name}; passed its built-in zstd check on a trial start just now); experimental"
    return (f"Node ({name}; the script reads the zstd frames itself and runs a built-in check on "
            "first use; a Node that fails it is not used, which only the same process learns); experimental")


PROBE_S = 8.0                        # a trial start of Node gets this long (its own check has 5 s)


def probe_node(timeout_s: float = PROBE_S) -> tuple[str, str]:
    """For `ccx doctor` (#904; the health check step of `ccx setup` calls it too): start our Node once, with no files, so it runs its start-up check and says
    whether it can read zstd. Not called by decoder_available() / describe(), which start no process. Waits at most `timeout_s` for an answer. Returns
    (state, detail), state one of: skip (nothing to try: decoding is off, Python reads zstd itself, or no Node), ok,
    bad, silent, timeout, unstarted. Never raises; ends only the process it started."""
    if decoder_available() != "node":
        return "skip", ""
    batch = _Batch([], [], Limits(), time.monotonic() + timeout_s)
    try:
        return batch.probe()
    except Exception as e:                  # a doctor row must never take the command down
        return "unstarted", type(e).__name__
    finally:
        batch.close()


def doctor_line(timeout_s: float = PROBE_S) -> str:
    """The `zstd decoder` row of `ccx doctor`: describe(), after one trial start of Node when Node would be used."""
    state, why = probe_node(timeout_s)
    text = describe()
    if state == "silent":
        return f"{text}; a trial start of it just now gave no usable answer, so it may not work"
    if state == "timeout":
        return f"{text}; a trial start of it just now did not answer within {timeout_s:g} s, so it may not work"
    if state == "unstarted":
        return f"{text}; a trial start of it just now failed ({why})"
    return text


# One line: no newline, no double quote, no percent sign and no exclamation mark, because a node that is a Windows
# .cmd shim goes through cmd.exe, which would change them (tests/test_zstd_rollouts_904.py checks). The needles come
# from the request, not from here. The script walks the zstd frame format itself (frame header, block headers, checksum,
# skippable frames) and gives every frame to a fresh zlib stream, because the zlib stream of some Node versions stops
# after the first frame and does not report a cut-off input (found on a CI runner, #904); a file that ends inside a
# frame, or between a frame header and its last block, is `truncated` whatever the stream says.
# Reads one JSON line from stdin: {files, needles, escaped, max_line, file_timeout_ms, out_limit}. Answers, per file i:
#   @@hello\n first line of every run          @@data i n\n + n bytes: lines that hold a needle, each ending in \n
#   @@end i ok LINES HITS DROPPED\n            @@end i partial truncated|long_needle LINES HITS DROPPED\n
#   @@end i fail corrupt|unreadable|file_timeout|out_limit\n          @@nozstd missing|selfcheck\n (this Node cannot be used)
SCRIPT = " ".join(x.strip() for x in r"""
const z=require('zlib'),fs=require('fs');
function w(b){return new Promise(function(r){process.stdout.write(b,r)})}
async function frames(src,onData,tick){
  let st=0,hb=Buffer.alloc(0),need=4,d=null,derr=null,left=0,lastb=false,ck=false;
  function start(){d=z.createZstdDecompress();d.on('data',onData);d.on('error',function(e){derr=e})}
  function drain(){return new Promise(function(r){function g(){d.removeListener('drain',g);d.removeListener('error',g);r()}d.on('drain',g);d.on('error',g)})}
  async function put(b){if(d&&derr===null&&b.length>0&&d.write(b)===false)await drain()}
  async function endf(){
    const x=d;d=null;
    if(derr===null)await new Promise(function(r){x.on('end',r);x.on('close',r);x.on('error',r);x.end()})
  }
  async function after(){
    if(lastb===false){st=3;need=3;return null}
    if(ck){st=5;need=4;return null}
    await endf();st=0;need=4;
    return derr===null?null:'corrupt'
  }
  try{
    for await(const c of src){
      let p=0;
      while(p<c.length){
        const t=await tick();if(t)return t;
        if(derr)return 'corrupt';
        if(st===4||st===7){
          const n=Math.min(left,c.length-p);
          if(st===4)await put(c.subarray(p,p+n));
          left-=n;p+=n;
          if(left===0){
            if(st===7){st=0;need=4}
            else{const r=await after();if(r)return r}
          }
          continue
        }
        const part=c.subarray(p,p+Math.min(need-hb.length,c.length-p));
        p+=part.length;hb=Buffer.concat([hb,part]);
        if(st===0){
          if(hb.length<4)continue;
          const m=hb.readUInt32LE(0);
          if(m===0xFD2FB528){start();await put(hb);hb=Buffer.alloc(0);st=1;need=1}
          else if(m>>>4===0x184D2A5){hb=Buffer.alloc(0);st=6;need=4}
          else return 'corrupt';
          continue
        }
        await put(part);
        if(hb.length<need)continue;
        if(st===1){
          const f=hb[0],ss=(f>>5)&1,fc=f>>6;
          const hn=(ss===1?0:1)+[0,1,2,4][f&3]+(fc===0?ss:[0,2,4,8][fc]);
          ck=((f>>2)&1)===1;hb=Buffer.alloc(0);
          if(hn>0){st=2;need=hn}else{st=3;need=3}
        }
        else if(st===2){hb=Buffer.alloc(0);st=3;need=3}
        else if(st===3){
          const h=hb[0]|(hb[1]<<8)|(hb[2]<<16),ty=(h>>1)&3;
          hb=Buffer.alloc(0);
          if(ty===3)return 'corrupt';
          lastb=(h&1)===1;left=ty===1?1:h>>>3;
          if(left>0)st=4;
          else{const r=await after();if(r)return r}
        }
        else if(st===5){
          hb=Buffer.alloc(0);await endf();st=0;need=4;
          if(derr)return 'corrupt'
        }
        else if(st===6){
          const n=hb.readUInt32LE(0);hb=Buffer.alloc(0);
          if(n>0){st=7;left=n}else{st=0;need=4}
        }
      }
    }
    if(st===0&&hb.length===0)return 'ok';
    if(d)await endf();
    return 'truncated'
  }finally{if(d)d.destroy()}
}
function raw(t,last){const b=Buffer.from(t),n=b.length*8+(last?1:0);return Buffer.concat([Buffer.from([0x28,0xb5,0x2f,0xfd,0,0x38,n&255,(n>>8)&255,(n>>16)&255]),b])}
async function selfcheck(){
  let o='';
  const a=Buffer.concat([raw('ab\n',true),raw('cd\n',true)]);
  async function* g(){yield a.subarray(0,5);yield a.subarray(5)}
  const r=await frames(g(),function(c){o+=c.toString()},async function(){return ''});
  if(r==='ok'&&o==='ab\ncd\n'){
    const ck=Buffer.from('28b52ffd240319000061620a3a098675','hex'),bad=Buffer.from(ck);
    bad[bad.length-1]^=255;
    async function* h(b){yield b}
    o='';
    const r2=await frames(h(ck),function(c){o+=c.toString()},async function(){return ''});
    if(r2==='ok'&&o==='ab\n')return await frames(h(bad),function(){},async function(){return ''})==='corrupt'
  }
  return false
}
async function one(r,i,f,nd){
  const NL=Buffer.from('\n'),CH=1048576,t0=Date.now();
  let st;
  try{st=fs.statSync(f)}catch(e){return w('@@end '+i+' fail unreadable\n')}
  if(st.size===0)return w('@@end '+i+' ok 0 0 0\n');
  let why='',lines=0,hits=0,drop=0,outb=0,ob=[],obl=0,pp=[],pl=0,head=[],hl=0,over=false;
  const esc=r.escaped&&new RegExp(r.escaped);
  function hit(b){return nd.some(function(n){return b.includes(n)})||esc&&b.includes('\\u00')&&esc.test(b.toString('latin1'))}
  function add(s){
    if(s.length===0)return;
    if(hl<4096){const h=s.subarray(0,4096-hl);head.push(h);hl+=h.length}
    if(over===false){if(pl+s.length>r.max_line){over=true;pp=[]}else pp.push(s)}
    pl+=s.length
  }
  function fin(){
    lines++;
    if(over){if(hit(Buffer.concat(head))){if(why==='')why='long_needle'}else drop++}
    else{const b=pp.length===1?pp[0]:Buffer.concat(pp);if(hit(b)){hits++;outb+=b.length+1;if(outb<=r.out_limit){ob.push(Buffer.from(b),NL);obl+=b.length+1}}}
    pp=[];pl=0;head=[];hl=0;over=false
  }
  function onData(c){
    let p=0,k;
    while((k=c.indexOf(10,p))>=0){add(c.subarray(p,k));fin();p=k+1}
    add(c.subarray(p))
  }
  async function flush(){
    if(obl===0)return;
    const b=Buffer.concat(ob);ob=[];obl=0;
    for(let o=0;o<b.length;o+=CH){const s=b.subarray(o,o+CH);await w(Buffer.concat([Buffer.from('@@data '+i+' '+s.length+'\n'),s]))}
  }
  async function tick(){
    if(Date.now()-t0>r.file_timeout_ms)return 'file_timeout';
    if(outb>r.out_limit)return 'out_limit';
    if(obl>=CH)await flush();
    return ''
  }
  const rs=fs.createReadStream(f);
  let res;
  try{res=await frames(rs,onData,tick)}
  catch(e){rs.destroy();return w('@@end '+i+' fail '+(/^E[A-Z]+$/.test(String(e.code))?'unreadable':'corrupt')+'\n')}
  if(res==='file_timeout'||res==='out_limit'||res==='corrupt')return w('@@end '+i+' fail '+res+'\n');
  if(res==='ok'&&(pl>0||over))fin();
  if(outb>r.out_limit)return w('@@end '+i+' fail out_limit\n');
  await flush();
  const tail=lines+' '+hits+' '+drop+'\n';
  if(res==='truncated')return w('@@end '+i+' partial truncated '+tail);
  return w('@@end '+i+(why?' partial '+why+' ':' ok ')+tail)
}
async function main(r){
  let tm;
  const sc=await Promise.race([selfcheck().catch(function(){return false}),new Promise(function(q){tm=setTimeout(function(){q(false)},r.sc_ms||5000)})]);
  clearTimeout(tm);
  if(sc===false){await w('@@nozstd selfcheck\n');process.exit(3)}
  const nd=r.needles.map(function(s){return Buffer.from(s)});
  await w('@@hello\n');
  for(let i=0;i<r.files.length;i++)await one(r,i,r.files[i],nd)
}
if(typeof z.createZstdDecompress==='function'){
  let q='';process.stdin.setEncoding('utf8');
  process.stdin.on('data',function(c){q+=c});
  process.stdin.on('end',function(){main(JSON.parse(q)).catch(function(e){process.exitCode=4})});
  process.stdout.on('error',function(){process.exit(5)})
}
else{process.stdout.write('@@nozstd missing\n');process.exitCode=3}
""".splitlines() if x.strip())


def _keep(lines: list[str], needles: Sequence[str]) -> list[str]:
    """Python-side filter, the same for every compressed source (Node's own filter is only there to send less)."""
    escaped = escaped_marks(needles)
    return [x for x in lines if any(n in x for n in needles) or (escaped and r"\u00" in x and re.search(escaped, x))]


def _lines_of(body: bytes) -> list[str]:
    parts = body.split(b"\n")
    if parts and not parts[-1]:
        parts.pop()
    return [x.decode("utf-8", errors="replace") for x in parts]


class _Batch:
    """One Node process over some files. run() yields a result for each file that got its @@end, in order, then
    leaves `state` saying why it stopped: done, no_decoder (no usable output at all), expired (the total time ran
    out) or crashed (the output went wrong after it had started: the file in flight has no @@end)."""

    def __init__(self, paths: list[Path], needles: Sequence[str], limits: Limits, deadline: float):
        self.paths, self.needles, self.limits, self.deadline = paths, list(needles), limits, deadline
        self.state = "new"
        self.proc: subprocess.Popen | None = None
        self.pid: int | None = None
        self.q: queue.Queue = queue.Queue(maxsize=64)
        self.stop = threading.Event()
        self.expired = False
        self.threads: list[threading.Thread] = []

    def _kill(self) -> None:
        from .osproc import kill_tree
        if self.proc and self.proc.poll() is None:
            kill_tree(self.pid)            # the whole tree: a node behind a .cmd shim is two processes
            try:
                self.proc.kill()
            except OSError:
                pass

    def _watch(self) -> None:
        """Ends our own Node when the total time is up, however the reading side is blocked."""
        if self.stop.wait(max(0.0, self.deadline - time.monotonic())):
            return
        self.expired = True
        self._kill()

    def _put(self, ev) -> None:
        while not self.stop.is_set():
            try:
                self.q.put(ev, timeout=0.5)
                return
            except queue.Full:
                continue

    def _read(self) -> None:
        out = self.proc.stdout
        try:
            while True:
                head = out.readline(HEAD_BYTES)
                if not head:
                    return self._put(("eof",))
                f = head.split()
                if not head.endswith(b"\n") or not f:
                    return self._put(("bad",))
                tag = f[0]
                if tag == b"@@hello" or tag == b"@@nozstd":
                    self._put((tag.decode(), f[1].decode("ascii", "replace") if len(f) > 1 else ""))
                elif tag == b"@@data" and len(f) == 3:
                    i, n = int(f[1]), int(f[2])
                    if not 0 <= n <= FRAME_MAX:
                        return self._put(("bad",))
                    body = out.read(n)
                    if len(body) < n:
                        return self._put(("eof",))
                    self._put(("data", i, body))
                elif tag == b"@@end" and len(f) >= 3:
                    self._put(("end", int(f[1]), [x.decode("ascii", "replace") for x in f[2:]]))
                else:
                    return self._put(("bad",))
        except (OSError, ValueError):
            self._put(("bad",))

    def _next(self):
        while True:
            if self.expired or time.monotonic() >= self.deadline:
                self.expired = True
                self._kill()
                return None
            try:
                return self.q.get(timeout=POLL_S)
            except queue.Empty:
                continue

    def _result(self, i: int, fields: list[str], chunks: list[bytes]) -> RolloutResult | None:
        path, kind = self.paths[i], fields[0]
        try:
            if kind == "fail" and len(fields) == 2 and fields[1] in FILE_WHY:
                return RolloutResult(path, "fail", fields[1])
            if kind == "ok":
                why, nums = "", fields[1:]
            elif kind == "partial" and len(fields) >= 2 and fields[1] in ("truncated", "long_needle"):
                why, nums = fields[1], fields[2:]
            else:
                return None
            total, hits, dropped = (int(x) for x in nums)
        except ValueError:
            return None
        lines = _lines_of(b"".join(chunks))
        if len(lines) != hits:
            return None
        return RolloutResult(path, "partial" if why else "ok", why, _keep(lines, self.needles), total, dropped)

    def _start(self, argv: list[str], extra: dict, req: bytes) -> bool:
        """Start our Node with the request on its stdin, the watchdog and the reader running first. False: it did
        not start."""
        from .osproc import group_flags
        env = {k: v for k, v in os.environ.items() if k != "NODE_OPTIONS"}
        env.update(extra)
        try:
            self.proc = subprocess.Popen([*argv, "-e", SCRIPT], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                         stderr=subprocess.DEVNULL, env=env, cwd=str(Path.home()), **group_flags())
        except OSError:
            return False
        self.pid = self.proc.pid
        self.state = "running"
        for fn in (self._watch, self._read):            # the watchdog is running before anything is written
            t = threading.Thread(target=fn, daemon=True)
            t.start()
            self.threads.append(t)
        try:
            self.proc.stdin.write(req)
            self.proc.stdin.flush()
        except OSError:                                  # Node already gone: its stdout still says why
            pass
        try:
            self.proc.stdin.close()
        except OSError:
            pass
        return True

    def probe(self) -> tuple[str, str]:
        """#904: ask a Node with no files to do nothing but its start-up check. (state, detail): ok | bad (it said
        @@nozstd; remembered in _BAD_NODES like a real decode would) | silent (it ended or spoke out of turn) |
        timeout | unstarted. Reads no session file; the Node ends by itself after @@hello."""
        node = _node()
        if not node:
            return "unstarted", "no Node found"
        argv, extra = node
        req = json.dumps({"files": [], "needles": [], "max_line": self.limits.max_line, "file_timeout_ms": 1000,
                          "out_limit": 0}).encode("ascii") + b"\n"
        if not self._start(argv, extra, req):
            return "unstarted", "it could not be started"
        ev = self._next()
        if ev is None or (self.expired and ev[0] in ("eof", "bad")):    # the watchdog ended it: a timeout, not silence
            self.state = "expired"
            return "timeout", ""
        if ev[0] == "@@nozstd":
            why = NOZSTD_WHY.get(ev[1], "its zstd stream does not work")
            _BAD_NODES[tuple(argv)] = why
            self.state = "no_decoder"
            return "bad", why
        if ev[0] == "@@hello":
            self.state = "done"
            _GOOD_NODES.add(tuple(argv))
            return "ok", ""
        self.state = "crashed"
        return "silent", ""

    def run(self) -> Iterator[RolloutResult]:
        node = _node()
        if not node:
            self.state = "no_decoder"
            return
        argv, extra = node
        req = json.dumps({"files": [str(p) for p in self.paths], "needles": self.needles, "escaped": escaped_marks(self.needles),
                          "max_line": self.limits.max_line, "file_timeout_ms": int(self.limits.file_s * 1000),
                          "out_limit": self.limits.out_bytes}).encode("ascii") + b"\n"
        if not self._start(argv, extra, req):
            self.state = "no_decoder"
            return
        expect, chunks, started = 0, [], False
        while expect < len(self.paths):
            ev = self._next()
            if ev is None:
                self.state = "expired"
                return
            tag = ev[0]
            if tag == "@@nozstd":
                _BAD_NODES[tuple(argv)] = NOZSTD_WHY.get(ev[1], "its zstd stream does not work")
            if tag in ("eof", "bad", "@@nozstd"):
                self.state = "expired" if self.expired else \
                    "no_decoder" if tag == "@@nozstd" or not started else "crashed"
                return
            started = True
            if tag == "@@hello":
                continue
            if ev[1] != expect:
                self.state = "crashed"
                return
            if tag == "data":
                chunks.append(ev[2])
                continue
            res = self._result(expect, ev[2], chunks)
            if res is None:
                self.state = "crashed"
                return
            expect, chunks = expect + 1, []
            yield res
        self.state = "done"

    def close(self) -> None:
        """End what this batch started: the process tree, the threads."""
        self.stop.set()
        if self.proc is not None:
            if self.state == "done":                      # it is on its way out by itself
                try:
                    self.proc.wait(timeout=2)
                except subprocess.TimeoutExpired:
                    pass
            self._kill()
            try:
                self.proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                pass
        for t in self.threads:
            t.join(timeout=5)
        if self.proc is not None and not any(t.is_alive() for t in self.threads):
            for s in (self.proc.stdout, self.proc.stdin):    # not while the reader is still inside a read
                try:
                    s.close()
                except (OSError, ValueError):
                    pass


def _iter_node(paths: list[Path], needles: Sequence[str], limits: Limits, deadline: float) -> Iterator[RolloutResult]:
    pos = 0
    while pos < len(paths):
        batch = _Batch(paths[pos:pos + limits.batch], needles, limits, deadline)
        try:
            for res in batch.run():
                pos += 1
                yield res
        finally:
            batch.close()
        if batch.state == "done":
            continue
        if batch.state in ("no_decoder", "expired"):
            why = "no_decoder" if batch.state == "no_decoder" else "total_timeout"
            for p in paths[pos:]:
                yield RolloutResult(p, "fail", why)
            return
        # crashed: the file in flight is tried once more on its own, in a fresh process; the rest go on in another
        one = _Batch(paths[pos:pos + 1], needles, limits, deadline)
        got = None
        try:
            for got in one.run():
                break
        finally:
            one.close()
        if one.state == "expired":
            for p in paths[pos:]:
                yield RolloutResult(p, "fail", "total_timeout")
            return
        yield got or RolloutResult(paths[pos], "fail", "crash")
        pos += 1


def _decode_py(zstd, path: Path, nb: list[bytes], limits: Limits, deadline: float) -> RolloutResult:
    t0 = time.monotonic()
    try:
        if os.path.getsize(path) == 0:
            return RolloutResult(path, "ok")
        f = zstd.ZstdFile(path)
    except OSError:
        return RolloutResult(path, "fail", "unreadable")

    def late() -> str:
        now = time.monotonic()
        return "total_timeout" if now >= deadline else "file_timeout" if now - t0 > limits.file_s else ""

    hit = byte_matcher(nb)
    lines, total, dropped, out, why = [], 0, 0, 0, ""
    with f:
        try:
            while True:
                if late():
                    return RolloutResult(path, "fail", late())
                seg = f.readline(limits.max_line + 1)
                if not seg:
                    break
                if seg.endswith(b"\n"):
                    body = seg[:-1]
                elif len(seg) > limits.max_line:               # too long: the first 4 KB decide, the rest is skipped
                    while True:
                        more = f.readline(CHUNK_BYTES)
                        if not more or more.endswith(b"\n"):
                            break
                        if late():
                            return RolloutResult(path, "fail", late())
                    total += 1
                    if hit(seg[:HEAD_BYTES]):
                        why = why or "long_needle"
                    else:
                        dropped += 1
                    continue
                else:
                    body = seg                                   # the last line has no newline
                total += 1
                if hit(body):
                    out += len(body) + 1
                    if out > limits.out_bytes:
                        return RolloutResult(path, "fail", "out_limit")
                    lines.append(body.decode("utf-8", errors="replace"))
        except EOFError:
            return RolloutResult(path, "partial", "truncated", lines, total, dropped)
        except zstd.ZstdError:
            return RolloutResult(path, "fail", "corrupt")
        except OSError:
            return RolloutResult(path, "fail", "unreadable")
    return RolloutResult(path, "partial" if why else "ok", why, lines, total, dropped)


def _iter_py(zstd, paths: list[Path], needles: Sequence[str], limits: Limits, deadline: float):
    nb = [n.encode("utf-8") for n in needles]
    for i, p in enumerate(paths):
        if time.monotonic() >= deadline:
            for q in paths[i:]:
                yield RolloutResult(q, "fail", "total_timeout")
            return
        yield _decode_py(zstd, p, nb, limits, deadline)


def iter_rollouts(paths: Iterable[str | Path], needles: Sequence[str], *, decoder: str | None = None,
                  limits: Limits | None = None) -> Iterator[RolloutResult]:
    """One RolloutResult per path, in order, each as soon as that file is read; the caller can stop early (close the
    generator, e.g. with contextlib.closing) and our own Node process tree is ended in the `finally`. `decoder`
    ("py314" or "node") forces a route, for tests; None asks decoder_available(). Never raises for a bad file."""
    plist = [Path(p) for p in paths]
    limits = limits or Limits()
    deadline = time.monotonic() + limits.total_s
    kind = decoder or decoder_available()
    zstd = _py_zstd() if kind == "py314" else None
    if kind == "py314" and zstd is not None:
        source = _iter_py(zstd, plist, needles, limits, deadline)
    elif kind == "node":
        source = _iter_node(plist, needles, limits, deadline)
    else:
        source = (RolloutResult(p, "fail", "no_decoder") for p in plist)
    try:
        for res in source:
            res.lines = _keep(res.lines, needles)
            yield res
    finally:
        source.close()
