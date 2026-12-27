- `scripts/build_site.py`: a folder at `--out` that holds anything the script did not write is left alone and named; the new site
  is built beside it and put in place when it is whole, so a build that fails leaves the old one (#2102). A `_site/` built before
  this version has no list of its files: remove it once yourself.
