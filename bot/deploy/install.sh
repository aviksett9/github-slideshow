#!/usr/bin/env bash
# Install / update the ML-AST bot on Ubuntu as a systemd service. Run as root:
#   curl -fsSL https://raw.githubusercontent.com/aviksett9/github-slideshow/claude/upbeat-brahmagupta-vy5f49/bot/deploy/install.sh | bash
set -euo pipefail
REPO=https://github.com/aviksett9/github-slideshow.git
BRANCH=${BRANCH:-claude/upbeat-brahmagupta-vy5f49}
DIR=/opt/ml-ast-bot

apt-get update -qq
DEBIAN_FRONTEND=noninteractive apt-get install -y -qq git python3-venv >/dev/null
id mlast >/dev/null 2>&1 || useradd --system --home "$DIR" --shell /usr/sbin/nologin mlast

if [ -d "$DIR/src/.git" ]; then
  git -C "$DIR/src" fetch -q origin "$BRANCH" && git -C "$DIR/src" checkout -q -B "$BRANCH" FETCH_HEAD
else
  mkdir -p "$DIR"
  git clone -q --depth 1 --branch "$BRANCH" "$REPO" "$DIR/src"
fi
[ -d "$DIR/venv" ] || python3 -m venv "$DIR/venv"
"$DIR/venv/bin/pip" install -q --upgrade pip
"$DIR/venv/bin/pip" install -q -r "$DIR/src/bot/requirements.txt"

if [ ! -f "$DIR/.env" ]; then
  cp "$DIR/src/bot/.env.example" "$DIR/.env"
  echo "Created $DIR/.env (paper mode). Add your demo keys there."
fi
mkdir -p "$DIR/data"
chown -R mlast:mlast "$DIR"
chmod 600 "$DIR/.env"

cp "$DIR/src/bot/deploy/ml-ast-bot.service" /etc/systemd/system/ml-ast-bot.service
systemctl daemon-reload
systemctl enable -q ml-ast-bot
systemctl restart ml-ast-bot
sleep 3
systemctl --no-pager --lines=15 status ml-ast-bot || true
echo
echo "Logs:   journalctl -u ml-ast-bot -f"
echo "Config: nano $DIR/.env   then   systemctl restart ml-ast-bot"
