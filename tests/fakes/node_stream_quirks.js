// Preloaded with `node -r` by tests/test_zstd_rollouts_904.py: makes zlib.createZstdDecompress behave the way a
// careless zstd stream can (#904): it swallows every error, so a cut-off input just ends without one. (The other
// behaviour seen on an older Node, stopping after the first frame, cannot be imitated from here; ccx/zstdlines.py does
// not depend on either, because it cuts the frames itself and gives each one a stream of its own.)
const z = require('zlib');
const { Transform } = require('stream');
const real = z.createZstdDecompress;
Object.defineProperty(z, 'createZstdDecompress', { configurable: true, enumerable: true, writable: true, value: function () {
  const inner = real.apply(z, arguments);
  let ended = false;
  const t = new Transform({
    transform(chunk, enc, cb) { if (ended) return cb(); inner.write(chunk, cb); },
    flush(cb) { inner.once('end', () => cb()); inner.once('error', () => cb()); inner.end(); },
  });
  inner.on('data', (d) => t.push(d));
  inner.on('end', () => { ended = true; });
  inner.on('error', () => { ended = true; });
  return t;
} });
