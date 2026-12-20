#!/bin/bash
set -euo pipefail

# Edit these values before pasting this script into the launch template.
AWS_REGION='us-east-1'
APP_ARTIFACT='s3://REPLACE-ME/event-tickets/v1.1.1/web.tar.gz'
DB_HOST='REPLACE-ME.rds.amazonaws.com'
DB_NAME='eventtickets'
DB_USER='ticketadmin'
DB_PASSWORD_PARAMETER='/basic-chaos/event-tickets/db-password'
SECRET_KEY_PARAMETER='/basic-chaos/event-tickets/secret-key'
# Set to 1 when the public listener uses HTTPS.
TICKETS_COOKIE_SECURE='0'

if [[ "$APP_ARTIFACT" == *REPLACE-ME* || "$DB_HOST" == REPLACE-ME* ]]; then
  echo 'Set APP_ARTIFACT and DB_HOST in user data before launching.' >&2
  exit 1
fi

export AWS_REGION
export AWS_DEFAULT_REGION="$AWS_REGION"
app_dir='/opt/event-tickets'
config_dir='/etc/event-tickets'
work_dir=$(mktemp -d)
trap 'rm -f -- "$work_dir/web.tar.gz" "$work_dir/rds-ca.pem"; rmdir -- "$work_dir"' EXIT

dnf install -y python3.12 python3.12-pip awscli-2
systemctl enable --now amazon-ssm-agent
if ! id eventtickets >/dev/null 2>&1; then
  useradd --system --user-group --no-create-home --shell /sbin/nologin eventtickets
fi
install -d -m 0755 "$app_dir"
install -d -m 0750 -o root -g eventtickets "$config_dir"

aws s3 cp "$APP_ARTIFACT" "$work_dir/web.tar.gz" --only-show-errors
tar -xzf "$work_dir/web.tar.gz" --no-same-owner -C "$app_dir"
python3.12 -m venv "$app_dir/.venv"
"$app_dir/.venv/bin/pip" install --disable-pip-version-check -r "$app_dir/requirements.txt"

curl --fail --silent --show-error --retry 3 \
  https://truststore.pki.rds.amazonaws.com/global/global-bundle.pem -o "$work_dir/rds-ca.pem"
install -m 0644 "$work_dir/rds-ca.pem" "$config_dir/rds-ca.pem"
install -m 0640 -o root -g eventtickets /dev/null "$config_dir/db-password"
aws ssm get-parameter --name "$DB_PASSWORD_PARAMETER" --with-decryption \
  --query 'Parameter.Value' --output text > "$config_dir/db-password"
install -m 0640 -o root -g eventtickets /dev/null "$config_dir/secret-key"
aws ssm get-parameter --name "$SECRET_KEY_PARAMETER" --with-decryption \
  --query 'Parameter.Value' --output text > "$config_dir/secret-key"

cat > "$config_dir/app.env" <<EOF
PGHOST=$DB_HOST
PGPORT=5432
PGDATABASE=$DB_NAME
PGUSER=$DB_USER
PGSSLMODE=verify-full
PGSSLROOTCERT=$config_dir/rds-ca.pem
DB_PASSWORD_FILE=$config_dir/db-password
SECRET_KEY_FILE=$config_dir/secret-key
TICKETS_COOKIE_SECURE=$TICKETS_COOKIE_SECURE
EOF
chmod 0640 "$config_dir/app.env"

cat > /etc/systemd/system/event-tickets.service <<'EOF'
[Unit]
Description=Flask event ticket registration
Wants=network-online.target
After=network-online.target

[Service]
User=eventtickets
Group=eventtickets
WorkingDirectory=/opt/event-tickets
EnvironmentFile=/etc/event-tickets/app.env
ExecStart=/opt/event-tickets/.venv/bin/gunicorn --bind 0.0.0.0:8080 --workers 2 --threads 2 --timeout 10 app:app
Restart=on-failure
RestartSec=3

[Install]
WantedBy=multi-user.target
EOF
systemctl daemon-reload
systemctl enable --now event-tickets.service
