#!/bin/bash
# Ships skills/<name>/SKILL.md into both Claude Code (~/.claude/skills/) and
# Antigravity (via `agy plugin install`, wrapped in a minimal plugin.json) -
# no marketplace involved in either direction. Safe to re-run any time you
# add/edit a skill here; it always installs the current on-disk content
# (uninstall-then-reinstall for agy, overwrite for claude), so this doubles
# as the "reinstall/update" path.
#
# Installed as /usr/local/bin/sync-skills by post_install.py (a real copy, not
# a symlink) - so this can't find its own skills/ via BASH_SOURCE like a
# normal script would; /workspace is always this project's workspace mount
# inside the devcontainer, so that's the one fixed point to resolve against.
set -euo pipefail
shopt -s nullglob

SKILLS_SRC="${SKILLS_SRC:-/workspace/skills}"
CLAUDE_SKILLS_DIR="${CLAUDE_CONFIG_DIR:-$HOME/.claude}/skills"
STAGING_DIR="$(mktemp -d)"
trap 'rm -rf "$STAGING_DIR"' EXIT

# Skip the targets of tools switched off in .devcontainer/tools.env, so a
# disabled tool's data dir is not re-created just to hold skills nobody reads.
# Falls back to "everything enabled" if the helper is missing.
[ -f /workspace/scripts/_tools.sh ] && . /workspace/scripts/_tools.sh
type tool_enabled >/dev/null 2>&1 || tool_enabled() { return 0; }

mkdir -p "$CLAUDE_SKILLS_DIR"
have_agy=false
command -v agy >/dev/null 2>&1 && have_agy=true

synced=0
for skill_dir in "$SKILLS_SRC"/*/; do
  name="$(basename "$skill_dir")"
  if [ ! -f "$skill_dir/SKILL.md" ]; then
    continue
  fi

  # Claude Code: plain personal-skill copy (this IS the format it reads directly).
  if tool_enabled claude; then
    rm -rf "${CLAUDE_SKILLS_DIR:?}/${name:?}"
    cp -r "$skill_dir" "$CLAUDE_SKILLS_DIR/$name"
    chmod -R a+rX "$CLAUDE_SKILLS_DIR/$name" 2>/dev/null || true
    echo "[claude] synced $name -> $CLAUDE_SKILLS_DIR/$name"
  fi

  # Antigravity, two ways, because they serve different readers.
  #
  # The global skills dir is the location agy documents for hand-written
  # skills, and the one multica's runtime scanner reads - it looks for the
  # provider's canonical directory, the same way it finds Claude's under
  # ~/.claude/skills. Installing only as a plugin left that directory empty,
  # so multica reported "No local skills found" for the Antigravity runtime
  # even though agy itself listed them.
  if tool_enabled agy; then
    AGY_GLOBAL="$HOME/.gemini/antigravity-cli/skills"
    mkdir -p "$AGY_GLOBAL"
    rm -rf "${AGY_GLOBAL:?}/${name:?}"
    cp -r "$skill_dir" "$AGY_GLOBAL/$name"
    chmod -R a+rX "$AGY_GLOBAL/$name" 2>/dev/null || true
    echo "[agy] synced $name -> $AGY_GLOBAL/$name"
  fi

  # Devin CLI: user skills directory (~/.config/devin/skills/)
  if tool_enabled devin; then
    DEVIN_GLOBAL="$HOME/.config/devin/skills"
    mkdir -p "$DEVIN_GLOBAL"
    rm -rf "${DEVIN_GLOBAL:?}/${name:?}"
    cp -r "$skill_dir" "$DEVIN_GLOBAL/$name"
    chmod -R a+rX "$DEVIN_GLOBAL/$name" 2>/dev/null || true
    echo "[devin] synced $name -> $DEVIN_GLOBAL/$name"
  fi

  # ...and as a plugin, which is what gives `agy plugin list/uninstall`
  # management over them.
  if $have_agy; then
    plugin_stage="$STAGING_DIR/$name"
    mkdir -p "$plugin_stage/skills/$name"
    printf '{"name": "%s"}\n' "$name" > "$plugin_stage/plugin.json"
    cp -r "$skill_dir"/. "$plugin_stage/skills/$name/"
    chmod -R a+rX "$plugin_stage/skills/$name" 2>/dev/null || true

    agy plugin uninstall "$name" >/dev/null 2>&1 || true
    if agy plugin install "$plugin_stage" >/tmp/sync-skills-agy.log 2>&1; then
      echo "[agy] synced $name"
    else
      echo "[agy] FAILED to sync $name (see /tmp/sync-skills-agy.log)" >&2
    fi
  fi

  synced=$((synced + 1))
done

if ! $have_agy && tool_enabled agy; then
  echo "[agy] agy CLI not found on PATH, skipped Antigravity sync" >&2
fi

echo "[+] Skill sync complete ($synced skill(s) processed)."
