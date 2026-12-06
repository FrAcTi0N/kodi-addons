#!/usr/bin/env bash
# Run once as root on the Debian VPS:   sudo bash setup.sh 'ssh-ed25519 AAAA... github-actions-kodi'
# Creates the web root and a deploy user that can ONLY run rsync into that web root.
# It does not touch your web server configuration - it prints what to do at the end.
set -euo pipefail

PUBKEY="${1:?usage: setup.sh '<public key of the GitHub deploy key>'}"
WEBROOT="${WEBROOT:-/var/www/kodi}"
DEPLOY_USER="${DEPLOY_USER:-kodideploy}"

apt-get update -qq
apt-get install -y -qq rsync >/dev/null

id "$DEPLOY_USER" >/dev/null 2>&1 || adduser --system --group --home "/home/$DEPLOY_USER" --shell /bin/sh "$DEPLOY_USER"
mkdir -p "$WEBROOT/zips" "/home/$DEPLOY_USER/.ssh"
chown -R "$DEPLOY_USER:$DEPLOY_USER" "$WEBROOT" "/home/$DEPLOY_USER"
chmod 755 "$WEBROOT"

# forced command: rrsync if the system has it, otherwise a tiny wrapper that only accepts "rsync --server"
if command -v rrsync >/dev/null 2>&1; then
  FORCED="$(command -v rrsync) $WEBROOT"
else
  cat > /usr/local/bin/kodi-rsync-only <<'EOF'
#!/bin/sh
cd "__WEBROOT__" || exit 1
case "$SSH_ORIGINAL_COMMAND" in
  "rsync --server "*) ;;
  *) echo "only rsync is allowed" >&2; exit 1 ;;
esac
case "$SSH_ORIGINAL_COMMAND" in
  *..*|*\;*|*\&*|*\|*|*\`*|*\$*|*\>*|*\<*) echo "rejected" >&2; exit 1 ;;
esac
exec $SSH_ORIGINAL_COMMAND
EOF
  sed -i "s#__WEBROOT__#$WEBROOT#" /usr/local/bin/kodi-rsync-only
  chmod 755 /usr/local/bin/kodi-rsync-only
  FORCED="/usr/local/bin/kodi-rsync-only"
fi

echo "restrict,command=\"$FORCED\" $PUBKEY" > "/home/$DEPLOY_USER/.ssh/authorized_keys"
chown -R "$DEPLOY_USER:$DEPLOY_USER" "/home/$DEPLOY_USER/.ssh"
chmod 700 "/home/$DEPLOY_USER/.ssh"
chmod 600 "/home/$DEPLOY_USER/.ssh/authorized_keys"

echo
echo "Deploy user '$DEPLOY_USER' is ready, web root: $WEBROOT"
for svc in nginx apache2; do
  if systemctl is-active --quiet "$svc" 2>/dev/null; then echo "Detected running web server: $svc"; fi
done
echo
echo "Next:"
echo " 1. add vps/nginx-kodi.conf or vps/apache-kodi.conf to the site for app.rotbot.eu and reload the web server"
echo " 2. from your own computer get the value for the GitHub secret VPS_KNOWN_HOSTS:"
echo "      ssh-keyscan -t ed25519 app.rotbot.eu"
