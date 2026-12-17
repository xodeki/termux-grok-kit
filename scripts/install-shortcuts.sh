#!/data/data/com.termux/files/usr/bin/bash
# Install the Termux:Widget shortcuts (tgfill-serve, tgfill-clip, otp) into ~/.shortcuts.
#
#   bash scripts/install-shortcuts.sh           # copy; existing files are kept (skipped)
#   bash scripts/install-shortcuts.sh --force   # replace existing files (the old copy is saved)
#
# Backups and old shortcuts go to ~/.shortcuts/.backup/. Termux:Widget does not list files or
# folders whose name starts with a dot, so they do not show up as tappable shortcuts.
# Old tgfill-chrome / tgfill-brave shortcuts, and *.bak-* files of our shortcuts left by earlier
# runs, are moved there. No other file in ~/.shortcuts is touched.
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
backup="$dest/.backup"
mkdir -p "$dest" || exit 1

# Move $1 into the backup folder as NAME.bak-<time>; never overwrites an existing backup.
to_backup() {
  mkdir -p "$backup" || return 1
  local base target n=1
  base="$(basename "$1").bak-$(date +%Y%m%d-%H%M%S)"
  target="$backup/$base"
  while [ -e "$target" ]; do target="$backup/$base.$n"; n=$((n + 1)); done
  mv "$1" "$target" && echo "$target"
}

for name in tgfill-serve tgfill-clip otp; do
  if [ ! -f "$src/$name" ]; then
    echo "missing: $src/$name" >&2
    exit 1
  fi
  if [ -e "$dest/$name" ]; then
    if [ "$force" -eq 0 ]; then
      echo "kept: $dest/$name already exists (use --force to replace it)"
      continue
    fi
    bk="$(to_backup "$dest/$name")" || exit 1
    echo "backup: $bk"
  fi
  cp "$src/$name" "$dest/$name" && chmod +x "$dest/$name" && echo "installed: $dest/$name"
done

# Superseded shortcuts (v0.2.10: tgfill-chrome and tgfill-brave became tgfill-serve).
for name in tgfill-chrome tgfill-brave; do
  if [ -e "$dest/$name" ] || [ -L "$dest/$name" ]; then
    bk="$(to_backup "$dest/$name")" || exit 1
    echo "moved old shortcut: $dest/$name -> $bk (replaced by tgfill-serve)"
  fi
done

# Backups left inside ~/.shortcuts by earlier installer runs (--force before v0.2.10).
for name in otp tgfill-brave tgfill-chrome tgfill-serve tgfill-clip; do
  for f in "$dest/$name".bak-*; do
    [ -e "$f" ] || [ -L "$f" ] || continue
    mkdir -p "$backup" || exit 1
    target="$backup/$(basename "$f")"
    n=1
    while [ -e "$target" ]; do target="$backup/$(basename "$f").$n"; n=$((n + 1)); done
    mv "$f" "$target" && echo "moved old backup: $f -> $target"
  done
done

echo
echo "Now refresh Termux:Widget: long-press the widget on the home screen and update it,"
echo "or remove the widget and add it again. Then tap tgfill-serve (form serve), tgfill-clip (form clip) or otp."
