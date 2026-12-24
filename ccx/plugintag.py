"""Which release tag the relayo plugin is pinned to, and the commands that install it or move it to another tag.
`ccx setup` runs or prints them, `ccx doctor` names them."""
from __future__ import annotations

from pathlib import Path

PLUGIN_SOURCE = "SUPERD6/relayo"     # the repository is its own marketplace (.claude-plugin/marketplace.json)
# The install commands, checked against `claude plugin install --help` (Claude Code 2.1.316) and
# `codex plugin add|marketplace add --help` (codex-cli 0.164.0 / 0.172.0). Needs the network; no login, no credentials.
# This is the unpinned form (the repository's default branch): the fallback when the release tag is not there.
PLUGIN_COMMANDS = {
    "claude": [["plugin", "install", "relayo", "--marketplace", PLUGIN_SOURCE, "--json"]],
    "codex": [["plugin", "marketplace", "add", PLUGIN_SOURCE], ["plugin", "add", "relayo@relayo"]],
}
# How each tool pins a marketplace to a git ref (checked for real, #686): Claude Code takes `owner/repo#ref` (or `@ref`)
# in `marketplace add` and in `install --marketplace`; Codex takes `owner/repo@ref` (or `--ref`). Both record the ref.
_PIN_SEP = {"claude": "#", "codex": "@"}


def _in_plugin_cache(path: Path) -> bool:
    """True for a copy the tools put in their plugin cache (`.../plugins/cache/...`): Codex's copy even carries a `.git`
    (checked 2026-11-30, #686), but it is a tagged release, not a working checkout."""
    parts = [x.lower() for x in path.parts]
    return any(a == "plugins" and b == "cache" for a, b in zip(parts, parts[1:]))


def _in_source_checkout(pkg_dir: Path | None = None) -> bool:
    """True when this ccx runs from a git checkout (editable install): its __version__ is then the last release number
    while the code is newer, so pinning the plugin to that tag would install an older plugin than the code. A `.git`
    (directory, or file in a worktree) right above the package counts, unless the package sits in a tool's plugin
    cache. `pkg_dir` is for tests."""
    pkg = (pkg_dir or Path(__file__).resolve().parent).resolve()
    return (pkg.parent / ".git").exists() and not _in_plugin_cache(pkg)


def tag_problem(version: str, checkout: bool = False) -> str | None:
    """Why ccx `version` has no release tag to pin the plugin to, or None when `v<version>` is one. Shared with doctor."""
    import re
    if not re.fullmatch(r"\d+\.\d+\.\d+", version):
        return f"ccx {version} is not a plain release number (dev, pre-release, .post or local build): it has no tag"
    if checkout:
        return f"this ccx runs from a source checkout, whose code can be newer than its version number {version}"
    return None


def unpinned_reason() -> str | None:
    """Why the plugin cannot be pinned to this ccx's tag, or None when it can."""
    from . import __version__
    return tag_problem(__version__, _in_source_checkout())


def release_tag() -> str | None:
    """`v<version>` for a plain release number (0.8.2) installed as a package, the tag the release flow pushes; None
    for a dev, pre-release, `.post`, local (`+local`) version or a source checkout (see `unpinned_reason`)."""
    from . import __version__
    return None if unpinned_reason() else f"v{__version__}"


def plugin_commands(agent: str, pinned: bool = True, tag: str | None = None) -> list[list[str]]:
    """The install commands of one tool; with `pinned` (the default) and a release version, the marketplace is fixed to
    the git tag of this ccx version (or to `tag`, when given) instead of following the default branch."""
    tag = (tag or release_tag()) if pinned else None
    if not tag:
        return [list(c) for c in PLUGIN_COMMANDS[agent]]
    pin = PLUGIN_SOURCE + _PIN_SEP[agent] + tag
    return [[pin if c == PLUGIN_SOURCE else c for c in cmd] for cmd in PLUGIN_COMMANDS[agent]]


def plugin_manual(agent: str, tag: str | None = None) -> list[str]:
    """The commands to run by hand, one per line (no `&&`: Windows PowerShell 5.1 has none); --json is for ccx's own use."""
    return [f"{agent} " + " ".join(c for c in cmd if c != "--json") for cmd in plugin_commands(agent, tag=tag)]


# Taking out an install made under another name than the present one. Codex keeps the plugin enabled when its marketplace
# goes, so the plugin goes first (`codex plugin remove`, codex-cli 0.177.3); Claude Code uninstalls it with the marketplace.
_DROP = {"claude": ["claude plugin marketplace remove {0}"],
         "codex": ["codex plugin remove {0}@{0}", "codex plugin marketplace remove {0}"]}


def plugin_switch_manual(agent: str, tag: str | None, old: str | None = None) -> list[str]:
    """Moving an installed plugin to another tag (checked 2026-11-30, #686): both tools refuse to add the relayo
    marketplace again from another source, and `plugin update` stays on the pinned tag, so the marketplace is removed
    first. Claude Code: removing it also uninstalls the plugin (and its saved options and data), the install brings it
    back, 2 commands. Codex: removal keeps the plugin enabled in config.toml, add + plugin add bring it back, 3.
    `old`: the name it was installed under, when that is the one before the rename (#1384, relayline). `tag` None: the
    unpinned commands."""
    from .sync import PLUGIN
    drop = [f"{agent} plugin marketplace remove {PLUGIN}"] if old in (None, PLUGIN) else [
        c.format(old) for c in _DROP[agent]]
    return [*drop,
            *(plugin_manual(agent, tag=tag) if tag else [f"{agent} " + " ".join(c for c in cmd if c != "--json")
                                                       for cmd in plugin_commands(agent, pinned=False)])]


_RELEASE_REF = r"v\d+\.\d+\.\d+"


def plugin_pin_note(agent: str, pins: dict | None = None) -> str | None:
    """For a plugin that is already enabled: where it stands against this ccx (None = nothing to say, or unreadable).
    Marketplace record gone (Codex, half a switch): the commands that finish it. Pinned to another tag: how to move it.
    Not pinned: it follows the default branch, how to pin it (optional)."""
    import re
    from . import __version__
    from .sync import PLUGIN, plugin_pins
    pin = (plugin_pins() if pins is None else pins).get(agent)
    if not pin:
        return None
    name = pin.get("name") or PLUGIN
    if pin.get("missing"):
        first = [c.format(name) for c in _DROP[agent][:-1]] if name != PLUGIN else []     # the marketplace is gone already
        return "\n".join([f"{agent}: the {name} plugin is enabled but its marketplace record is gone (a `{agent} "
                           f"plugin marketplace remove {name}` not followed by the add?), so it cannot be updated "
                           "until the marketplace is added again. To finish, in order:",
                           *[f"    {c}" for c in [*first, *plugin_manual(agent)]]])
    tag = release_tag()
    if name != PLUGIN:
        # installed before the rename (#1384): it goes on working. Not pinned, Claude Code also goes on updating it (the
        # marketplace keeps an entry under the old name); Codex refuses to update it: the marketplace's own name changed
        return "\n".join([f"{agent}: the plugin is installed under its old name {name}; the project is now {PLUGIN}. "
                           f"To move it to {PLUGIN}, in order:",
                           *[f"    {c}" for c in plugin_switch_manual(agent, tag, old=name)]])
    if not tag or pin.get("ref") == tag:
        return None
    ver = f" (version {pin['version']})" if pin.get("version") else ""
    steps = {"claude": "removing the marketplace also uninstalls the plugin and its saved data, the install brings it "
                       "back: 2 commands", "codex": "removing the marketplace keeps the plugin enabled, then add and "
                                                    "plugin add bring it back: 3 commands"}[agent]
    ref = pin.get("ref")
    if ref and re.fullmatch(_RELEASE_REF, ref):
        head = (f"{agent}: the plugin is pinned to {ref}{ver}, this ccx is {__version__}; `plugin update` stays "
                f"on {ref}. To move it to {tag} ({steps}), in order:")
    elif ref:
        head = (f"{agent}: the plugin is pinned to {ref}{ver}, which is not a release tag, this ccx is {__version__}. "
                f"To move it to {tag} ({steps}), in order:")
    else:
        head = (f"{agent}: the plugin follows the repository's default branch{ver}, not a tag. Optional: to pin it to "
                f"{tag} ({steps}), in order:")
    return "\n".join([head, *[f"    {c}" for c in plugin_switch_manual(agent, tag)]])


def plugin_name_note(agent: str, enabled: list[str], pins: dict | None = None) -> str:
    """For a plugin enabled under the name from before the rename (#1384): how to get to one plugin under the new name.
    `enabled` is what `sync.plugin_names` found for `agent`."""
    from .sync import OLD_PLUGIN, PLUGIN
    if PLUGIN in enabled:
        return "\n".join([f"{agent}: the plugin is enabled twice, as {PLUGIN} and under its old name {OLD_PLUGIN}, so its "
                          "skills are there twice and its hooks run twice. To drop the old one, in order:",
                          *[f"    {c.format(OLD_PLUGIN)}" for c in _DROP[agent]]])
    pin = (pins or {}).get(agent) or {}
    if pin.get("name") == OLD_PLUGIN and (note := plugin_pin_note(agent, pins)):
        return note
    # the marketplace already has the new name (the old install command run after the rename), or its record is unreadable
    return "\n".join([f"{agent}: the plugin is installed under its old name {OLD_PLUGIN}; the project is now {PLUGIN}. "
                      f"To move it to {PLUGIN}, in order:",
                      *[f"    {c}" for c in plugin_switch_manual(agent, release_tag(), old=pin.get("name") or OLD_PLUGIN)]])
