#!/data/data/com.termux/files/usr/bin/bash
# Install the Termux:Widget shortcuts (tgfill-chrome, tgfill-brave, otp) into ~/.shortcuts.
#
#   bash scripts/install-shortcuts.sh           # copy; existing files are kept (skipped)
#   bash scripts/install-shortcuts.sh --force   # replace existing files (the old copy is saved as .bak-<time>)
#
# Needs the Termux:Widget add-on (from the same source as Termux).

set -u
force=0
case "${1:-}" in
  --force) force=1 ;;
  "") ;;
  *) echo "usage: bash scripts/install-shortcuts.sh [--force]" >&2; exit 2 ;;
esac

src="$(cd "$(dirname "$0")" && pwd)/shortcuts"
dest="${HOME}/.shortcuts"
mkdir -p "$dest" || exit 1

for name in tgfill-chrome tgfill-brave otp; do
  if [ ! -f "$src/$name" ]; then
    echo "missing: $src/$name" >&2
    exit 1
  fi
  if [ -e "$dest/$name" ]; then
    if [ "$force" -eq 0 ]; then
      echo "kept: $dest/$name already exists (use --force to replace it)"
      continue
    fi
    bk="$dest/$name.bak-$(date +%Y%m%d-%H%M%S)"
    cp -p "$dest/$name" "$bk"
    echo "backup: $bk"
  fi
  cp "$src/$name" "$dest/$name" && chmod +x "$dest/$name" && echo "installed: $dest/$name"
done

echo
echo "Now refresh Termux:Widget: long-press the widget on the home screen and update it,"
echo "or remove the widget and add it again. Then tap tgfill-chrome (Chrome), tgfill-brave (Brave) or otp."
