#!/bin/sh
# Mac only: set up the real daily run, let launchd start it once, then take it away.
# Writes to ~/Library/LaunchAgents, so it is for a throwaway machine such as a CI runner.
set -eu
[ "$(uname)" = Darwin ] || { echo "needs macOS"; exit 1; }
job="gui/$(id -u)/com.agent-habits.daily"
plist="$HOME/Library/LaunchAgents/com.agent-habits.daily.plist"
tmp=$(mktemp -d)
export HABITS_HOME="$tmp/data" PATH="$tmp/bin:$PATH"
mkdir -p "$tmp/bin" "$HOME/.claude/projects"
printf '#!/bin/sh\necho "{}"\n' > "$tmp/bin/claude"  # nothing to read, so it is never asked anything
chmod +x "$tmp/bin/claude"
habits="$(cd "$(dirname "$0")/.." && pwd)/skills/habits/scripts/habits.py"

python3 "$habits" install --agents claude-code --settings "$tmp/settings.json" --daily 21:00 --model-cli claude | tee "$tmp/out"
grep -q "through launchd" "$tmp/out"
plutil -lint "$plist"
launchctl kickstart "$job"
i=0
until grep -q last_nightly "$HABITS_HOME/state.json" 2>/dev/null; do
  i=$((i + 1))
  [ $i -lt 60 ] || { echo "launchd never finished the run"; launchctl print "$job"; exit 1; }
  sleep 1
done
echo "launchd ran it:"; grep -A2 last_nightly "$HABITS_HOME/state.json"
python3 "$habits" uninstall --settings "$tmp/settings.json"
[ ! -f "$plist" ] && ! launchctl print "$job" 2>/dev/null
echo ok
