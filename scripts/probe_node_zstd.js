// Prints how this Node's zlib.createZstdDecompress treats the cases ccx/zstdlines.py has to get right (#904): one
// frame, two frames in a row, a frame cut short. The frames are made here out of stored blocks, so any Node that has
// the stream can run it. Only for reading in a CI log (the zstd-node job); nothing imports it.
const z = require('zlib');
function frame(text) {
  const d = Buffer.from(text);
  const h = Buffer.from([d.length * 8 + 1 & 255, (d.length * 8 + 1) >> 8 & 255, (d.length * 8 + 1) >> 16 & 255]);
  return Buffer.concat([Buffer.from([0x28, 0xb5, 0x2f, 0xfd, 0x00, 0x38]), h, d]);
}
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
})();
