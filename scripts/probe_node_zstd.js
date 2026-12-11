// Prints how this Node's zlib.createZstdDecompress treats the cases ccx/zstdlines.py has to get right (#904): one
// frame, two frames in a row, a frame cut short. The frames are made here out of stored blocks, so any Node that has
// the stream can run it. Only for reading in a CI log (the zstd-node job); nothing imports it.
const z = require('zlib');
function frame(text) {
  const d = Buffer.from(text);
  const h = Buffer.from([d.length * 8 + 1 & 255, (d.length * 8 + 1) >> 8 & 255, (d.length * 8 + 1) >> 16 & 255]);
  return Buffer.concat([Buffer.from([0x28, 0xb5, 0x2f, 0xfd, 0x00, 0x38]), h, d]);
}
// Made-up frames compressed by Node's zstdCompressSync: ZIP is a frame with a compressed block and no checksum, CK has
// the checksum flag on. Damage is one flipped byte.
const ZIP = Buffer.from('28b52ffd60a1022d0b0076543e215087d6012065cc6693d2646355517c59e144666cbd45e0db53024f1067e610b306330036003300c9ee3249b2aad461fa50eab03f0e7e8a94bfdb72ce62eca84afb395e910eec6e41ed0aa44dd22608651555fa1a7fecc65e1f010ac79cec025fc4b6deb5412bc9d38eb73fe877de2c07e5a707614e654fb35429f467c7160cba22fda6091c3e4317b0c2d068d2ee0204aca1680b8bd277ddc07ecbe9281d901b832f3e6bec59fd0c15cdb98797ce2ca7190d378a7637298d2f9f63bde028d7c3efef018439e75c2505a483c2204f26ed704318690e15883f4f3354298abde065ce5d06b128094422297d5ef13b365c94c67ee9585b0d775c2b20608241165c79a424980bd2a8a7a8ee664812aa8a6bc5c301169cd30bc5646d8c04352e3176afb8ae93a7695dae5c448db3fa9df2b5201605c628cc450410b27c75272f19912800c70d9be9ca7ceee0efddeed337dc45806f7f80186845000f0b867b260bb6330f', 'hex');
const CK = Buffer.from('28b52ffd2470ed0200a245131880b76dc88848fbf8bbdbeecb279118919be886ce94cb0d1666b13a52249ece706175a438f8a6b2cce2e32986e10aa4f3e3d8d9b188c09e88b264114787abe9c19b4b0f209f745df809615d08040047042922e01a619f68cd3104947ae5', 'hex');
function flip(b, i) { const c = Buffer.from(b); c[i < 0 ? c.length + i : i] ^= 0xff; return c; }
async function run(name, buf) {
  const d = z.createZstdDecompress();
  let n = 0, err = 'none';
  d.on('error', (e) => { err = e.code || String(e); });
  const done = new Promise((r) => { d.on('end', r); d.on('error', r); d.on('close', r); });
  d.on('data', (c) => { n += c.length; });
  d.end(buf);
  await done;
  console.log(name + ': ' + n + ' bytes out, error: ' + err);
}
(async () => {
  console.log('node ' + process.version + ' createZstdDecompress: ' + typeof z.createZstdDecompress);
  if (typeof z.createZstdDecompress !== 'function') return;
  const a = frame('aaaa\n'), b = frame('bbbbbb\n');
  await run('one frame (5 bytes expected)', a);
  await run('two frames (12 bytes expected)', Buffer.concat([a, b]));
  await run('second frame cut (5 to 11 bytes, an error expected)', Buffer.concat([a, b.subarray(0, b.length - 3)]));
  await run('first frame cut (0 to 4 bytes, an error expected)', a.subarray(0, a.length - 2));
  await run('compressed frame, whole (929 bytes expected)', ZIP);
  await run('compressed frame, byte 20 flipped (an error expected)', flip(ZIP, 20));
  await run('compressed frame, byte 271 flipped (an error expected)', flip(ZIP, 271));
  await run('checksum frame, whole (112 bytes expected)', CK);
  await run('checksum frame, last byte flipped (an error expected)', flip(CK, -1));
  await run('two compressed frames, second one damaged (929 to 1858 bytes, an error expected)', Buffer.concat([ZIP, flip(ZIP, 20)]));
})().catch((e) => { console.log('probe stopped: ' + e); });
