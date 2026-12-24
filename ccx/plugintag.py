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


def plugin_switch_manual(agent: str, tag: str) -> list[str]:
    """Moving an installed plugin to another tag (checked 2026-11-30, #686): both tools refuse to add the relayo
    marketplace again from another source, and `plugin update` stays on the pinned tag, so the marketplace is removed
    first. Claude Code: removing it also uninstalls the plugin (and its saved options and data), the install brings it
    back, 2 commands. Codex: removal keeps the plugin enabled in config.toml, add + plugin add bring it back, 3."""
    return [f"{agent} plugin marketplace remove relayo", *plugin_manual(agent, tag=tag)]


_RELEASE_REF = r"v\d+\.\d+\.\d+"


def plugin_pin_note(agent: str, pins: dict | None = None) -> str | None:
    """For a plugin that is already enabled: where it stands against this ccx (None = nothing to say, or unreadable).
    Marketplace record gone (Codex, half a switch): the commands that finish it. Pinned to another tag: how to move it.
    Not pinned: it follows the default branch, how to pin it (optional)."""
    import re
    from . import __version__
    from .sync import plugin_pins
    pin = (plugin_pins() if pins is None else pins).get(agent)
    if not pin:
        return None
    if pin.get("missing"):
        return "\n".join([f"{agent}: the relayo plugin is enabled but its marketplace record is gone (a `{agent} "
                           "plugin marketplace remove relayo` not followed by the add?), so it cannot be updated "
                           "until the marketplace is added again. To finish, in order:",
                           *[f"    {c}" for c in plugin_manual(agent)]])
    tag = release_tag()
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


# Taking one install out. Codex keeps the plugin enabled when its marketplace goes, so both have to go; Claude Code
# uninstalls it with the marketplace (codex-cli 0.180.0, Claude Code 2.1.358).
_TAKE_OUT = {"claude": "claude plugin uninstall {key}", "codex": "codex plugin remove {key}"}
_GOES_WITH_MARKETPLACE = ("claude",)


def plugin_name_note(agent: str) -> str | None:
    """For a plugin enabled under the name from before the rename (#1384): the commands that lead to one plugin under the
    new name. None when there is nothing to move, or when it comes from somebody else's marketplace of that name.
    It goes on working until then. Not pinned, Claude Code also goes on updating it (the marketplace keeps an entry under
    the old name); Codex refuses to update it, because the marketplace's own name changed."""
    from .sync import OLD_PLUGIN, PLUGIN, PLUGIN_NAMES, plugin_keys, plugin_marketplaces
    ours = plugin_marketplaces(agent)
    keys = {k: k.partition("@")[2] for k in plugin_keys().get(agent, [])}
    keys = {k: m for k, m in keys.items() if m in PLUGIN_NAMES and ours.get(m, True)}
    old = {k: m for k, m in keys.items() if k.startswith(OLD_PLUGIN + "@")}
    kept = {m for k, m in keys.items() if k not in old}                     # marketplaces the new plugin came from
    if not old:
        return None
    # one plugin has to be left: a marketplace the new one does not use goes too, since a later add would be refused
    drop = [m for m, own in ours.items() if own and m not in kept and (m in old.values() or not kept)]
    steps = [_TAKE_OUT[agent].format(key=k) for k, m in old.items() if not (agent in _GOES_WITH_MARKETPLACE and m in drop)]
    steps += [f"{agent} plugin marketplace remove {m}" for m in drop]
    if kept:
        head = (f"{agent}: the plugin is enabled twice, as {PLUGIN} and under its old name {OLD_PLUGIN}, so its skills are "
                "there twice and its hooks run twice. To drop the old one, in order:")
    else:
        head = (f"{agent}: the plugin is installed under its old name {OLD_PLUGIN}; the project is now {PLUGIN}. To move it "
                f"to {PLUGIN}, in order:")
        steps += plugin_manual(agent)
    return "\n".join([head, *[f"    {c}" for c in steps]])
