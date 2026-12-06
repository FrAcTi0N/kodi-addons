#!/usr/bin/env bash
# Upload ./site to the VPS with rsync over SSH. Zips first, the index (addons.xml) last, so Kodi never sees an
# index that points to a file that is not there yet. Needs: VPS_HOST VPS_USER VPS_SSH_KEY VPS_KNOWN_HOSTS
set -euo pipefail
: "${VPS_HOST:?}" "${VPS_USER:?}" "${VPS_SSH_KEY:?}" "${VPS_KNOWN_HOSTS:?}"

umask 077
mkdir -p ~/.ssh
printf '%s\n' "$VPS_SSH_KEY" > ~/.ssh/kodi_deploy
printf '%s\n' "$VPS_KNOWN_HOSTS" > ~/.ssh/known_hosts
SSH="ssh -i $HOME/.ssh/kodi_deploy -o IdentitiesOnly=yes -o StrictHostKeyChecking=yes -o BatchMode=yes"
RSYNC=(rsync -rt --checksum --mkpath --chmod=D755,F644 -e "$SSH")
DEST="$VPS_USER@$VPS_HOST"
site=${SITE_DIR:-site}

# 1. the zips of every add-on built in this run; older versions of the same add-on are removed
while read -r id; do
  [ -n "$id" ] || continue
  echo ">> zips/$id"
  "${RSYNC[@]}" --delete "$site/zips/$id/" "$DEST:zips/$id/"
done < "$site/.built"

# 2. top-level files, index last
"${RSYNC[@]}" "$site"/*.zip "$DEST:"
"${RSYNC[@]}" "$site/index.html" "$DEST:"
"${RSYNC[@]}" "$site/addons.xml" "$DEST:"
"${RSYNC[@]}" "$site/addons.xml.md5" "$DEST:"
echo "deployed."
