"""Which file names look like they hold a key or a password: ccx does not commit such a file for anybody unless git has
it already (ccx/staging.py). Names only, never the text: a key written into an ordinary file is not found this way.
The one list; whoever else has to leave such files out asks here."""
from __future__ import annotations

import fnmatch

# lower case, compared with each file's own name
NAMES = (".env", ".env.*", "*.env", ".envrc", "*.pem", "*.key", "*.p12", "*.pfx", "*.jks", "*.keystore", "*.kdbx", "*.ppk",
         "id_rsa*", "id_dsa*", "id_ecdsa*", "id_ed25519*", ".netrc", "_netrc", ".npmrc", ".pypirc", ".pgpass",
         ".git-credentials", ".htpasswd", ".dockercfg", "credentials", "credentials.json", ".credentials.json",
         "auth.json", "token.json", "client_secret*.json", "service-account*.json", "service_account*.json",
         "secrets.json", "secrets.toml", "secrets.yaml", "secrets.yml", "*.tfvars")
# what people do commit: a public key, a sample that says which settings there are, and code or a page about them
SHARED = ("*.pub", "*.example", "*.sample", "*.template", "*.dist", "example.env", "sample.env", "template.env",
          "*.py", "*.js", "*.ts", "*.go", "*.rs", "*.java", "*.md")
FOLDERS = {".ssh", ".aws", ".gnupg"}         # everything in one, whatever its name


def is_key(name: str) -> bool:
    """`name`: a path as git says it (forward slashes)."""
    *above, last = name.casefold().rstrip("/").split("/")
    if any(fnmatch.fnmatchcase(last, x) for x in SHARED):
        return False
    return any(fnmatch.fnmatchcase(last, x) for x in NAMES) or not FOLDERS.isdisjoint(above)
