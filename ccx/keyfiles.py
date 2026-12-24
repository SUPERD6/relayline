"""Which file names look like they hold a key or a password: ccx does not commit such a file for anybody unless git has
it already (ccx/staging.py). Names only, never the text: a key written into an ordinary file is not found this way.
Whoever has to leave such files out of what ccx keeps asks here. Two lists are about something else: the places of
sign-ins below the home folder that sub-agents may not read (credential_guard.OTHER_LOGINS; each of them is a key here
too, a test says so), and what an evaluation never copies from the person's homes (scripts/eval/daily_home.py NEVER):
that one also takes wide patterns such as `*secret*`, which here would keep ordinary work out of a commit."""
from __future__ import annotations

import fnmatch

# lower case, compared with each file's own name
NAMES = (".env", ".env.*", "*.env", ".envrc", "*.pem", "*.key", "*.p12", "*.pfx", "*.jks", "*.keystore", "*.kdbx", "*.ppk",
         "id_rsa*", "id_dsa*", "id_ecdsa*", "id_ed25519*", ".netrc", "_netrc", ".npmrc", ".pypirc", ".pgpass",
         ".git-credentials", ".htpasswd", ".dockercfg", "credentials", "credentials.json", ".credentials.json",
         "auth.json", "oauth_creds*", ".claude.json", "token", "token.json", "*.token",
         "client_secret*.json", "service-account*.json", "service_account*.json",
         "secrets.json", "secrets.toml", "secrets.yaml", "secrets.yml", "*.tfvars")
# what people do commit: a public key, a sample that says which settings there are, and code or a page about them
SHARED = ("*.pub", "*.example", "*.sample", "*.template", "*.dist", "example.env", "sample.env", "template.env",
          "*.py", "*.js", "*.ts", "*.go", "*.rs", "*.java", "*.md")
FOLDERS = {".ssh", ".aws", ".gnupg"}         # everything in one, whatever its name
IN = {("gh", "hosts.yml"), ("github cli", "hosts.yml")}       # only in that folder: elsewhere the name is an ordinary one


def is_key(name: str) -> bool:
    """`name`: a path as git says it (forward slashes)."""
    *above, last = name.casefold().rstrip("/").split("/")
    if any(fnmatch.fnmatchcase(last, x) for x in SHARED):
        return False
    return (any(fnmatch.fnmatchcase(last, x) for x in NAMES) or not FOLDERS.isdisjoint(above)
            or (above[-1] if above else "", last) in IN)
