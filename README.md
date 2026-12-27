# infra-ansible

Ansible playbooks for bootstrapping and configuring uye servers.

## What's included

| Role | Purpose |
|---|---|
| `common` | Base packages, timezone, hostname |
| `users` | User accounts, SSH keys, sudo |
| `ufw` | Firewall rules (default deny-in) |
| `docker` | Docker CE + Compose plugin |
| `git` | Clone and keep in sync git repositories (public HTTPS + private via GitHub App) |
| `edge` | Cloudflare DNS certificate and renewal timer |
| `wireguard` | WireGuard VPN server |
| `storage` | Mount block devices, persist in `/etc/fstab` |
| `uye_deploy` | Signed release executor (`uye-deploy` + systemd timer) for infra-postgres, uye-mail, uye-mail-server, infra-keycloak, infra-observability, infra-telemetry, infra-mongodb, infra-rabbitmq, infra-edge, infra-portainer and the uyepress, uyeradio, uyecast, uyecat, tg-alerter, proxy-service, infra-trawl, uye-gate, Lexikon and SHM applications |

## Quick start

```bash
# 1. Install required Ansible collections
ansible-galaxy collection install -r requirements.yml

# 2. Edit inventory
cp inventory/hosts.yml inventory/hosts.yml  # update IPs and users

# 3. Set variables
# group_vars/all.yml      — global defaults
# group_vars/<group>.yml  — per-group overrides
# host_vars/<host>.yml    — per-host overrides

# 4. Dry-run first
ansible-playbook -i inventory/hosts.yml playbooks/bootstrap.yml --check --diff

# 5. Apply
ansible-playbook -i inventory/hosts.yml playbooks/bootstrap.yml
```

## Requirements

- Ansible >= 2.14
- Python 3.9+
- Collections: `ansible.posix`, `community.general` (installed via `requirements.yml`)

## Secrets

Secrets are never committed. Two patterns are used:

- **WireGuard keys** — generated locally by `playbooks/keygen.yml` and stored in `secrets/wireguard.yml` (gitignored). Back this file up externally; losing it requires regenerating all keys and re-importing configs on every device.
- **Everything else** — pulled at runtime via a lookup plugin pointed at your secrets manager, or from the local `.env` file. Each role's `defaults/main.yml` marks secret variables with the expected lookup pattern.

---

## Bootstrapping a fresh Ubuntu server

A complete walkthrough from zero to a hardened, SSH-accessible server.

### 1. Prerequisites

On your **control machine** (laptop / workstation):

- Ansible ≥ 2.14: `pip install ansible`
- Python 3.9+
- This repository cloned locally

### 2. Set up SSH access

**a. Generate a key pair** (skip if you already have one)

```bash
ssh-keygen -t ed25519 -C "you@example.com"
# Creates ~/.ssh/id_ed25519 (private) and ~/.ssh/id_ed25519.pub (public)
```

**b. Install the public key on the server**

*Option A — cloud provider console (recommended):* When creating the server on DigitalOcean / Hetzner / AWS / etc., paste the contents of `~/.ssh/id_ed25519.pub` into the SSH key field. The provider writes it into `root`'s `authorized_keys` automatically.

*Option B — password-based SSH:* If the server already has a root password you can reach:

```bash
ssh-copy-id -i ~/.ssh/id_ed25519.pub root@<server-ip>
```

**c. Verify the connection before touching Ansible**

```bash
ssh -i ~/.ssh/id_ed25519 root@<server-ip>
# Accept the host fingerprint when prompted, then exit
```

**d. Grant passwordless sudo** (skip if connecting as `root`)

Ansible uses `become: true` but cannot supply a sudo password interactively over SSH — it will time out. Do this once via an interactive session before running any playbook:

```bash
ssh -i ~/.ssh/id_ed25519 <user>@<server-ip>
echo "<user> ALL=(ALL) NOPASSWD:ALL" | sudo tee /etc/sudoers.d/<user>
sudo chmod 440 /etc/sudoers.d/<user>
exit
```

The `users` role will maintain this going forward.

### 3. Install Ansible collections

Run once from the repo root:

```bash
ansible-galaxy collection install -r requirements.yml
```

### 4. Update the inventory

Edit `inventory/hosts.yml` and replace the placeholder values:

```yaml
all:
  children:
    servers:
      hosts:
        server1:
          ansible_host: <server-ip>          # your server's IP or hostname
          ansible_user: root                  # or ubuntu / debian depending on image
          ansible_ssh_private_key_file: ~/.ssh/id_ed25519
```

#### SSH access (uye-home)

The checked-in inventory points `uye-home` at the SSH alias `uyehome`, so the operator's
`~/.ssh/config` decides the route and the key:

```
Match originalhost uyehome exec "arp -n 192.168.1.1 2>/dev/null | grep -q <home-router-mac>"
    HostName 192.168.1.15

Host uyehome
    HostName 10.0.0.1          # WireGuard address when away from home
    User rwrotson
    IdentityFile ~/.ssh/homeserver_ed25519
    IdentitiesOnly yes
    HostKeyAlias uyehome
```

`10.0.0.1` only works while the WireGuard tunnel to uye-home is up; another full-tunnel VPN
can route `10.0.0.0/24` elsewhere and make SSH fail before the banner. Check with
`route -n get 10.0.0.1` (expect the WireGuard utun) and `ansible -i inventory/hosts.yml servers -m ping`.

### 5. Configure variables

Open `group_vars/all.yml` and set at minimum:

```yaml
timezone: Europe/Berlin   # or UTC, America/New_York, etc.

users:
  - name: igor
    groups: [sudo]
    sudo: true
    ssh_public_keys:
      - "ssh-ed25519 AAAA..."   # contents of ~/.ssh/id_ed25519.pub
```

The `users` role creates this account, installs the SSH key, and grants passwordless sudo. After `bootstrap.yml` runs you can SSH in as this user instead of root.

To open additional firewall ports, override `ufw_rules` (default is SSH only):

```yaml
ufw_rules:
  - port: "22"
    comment: SSH
  - port: "443"
    proto: tcp
    comment: HTTPS
```

### 6. Verify Ansible connectivity

```bash
ansible -i inventory/hosts.yml servers -m ansible.builtin.ping
```

You should see `"ping": "pong"` for each host.

### 7. Dry-run first

```bash
ansible-playbook -i inventory/hosts.yml playbooks/bootstrap.yml --check --diff
```

Review the diff output — no changes are applied in check mode.

### 8. Apply

```bash
ansible-playbook -i inventory/hosts.yml playbooks/bootstrap.yml
```

**What the playbook does:**

| Role | Effect |
|---|---|
| `common` | apt update, installs base packages (curl, git, htop, unzip, vim), sets timezone and hostname |
| `users` | Creates user accounts, installs SSH authorized keys, grants NOPASSWD sudo |
| `ufw` | Installs UFW, sets default-deny inbound / allow outbound, applies your rule list, enables the firewall |

### 9. Next steps

Once the server is bootstrapped, use the role-specific playbooks as needed:

```bash
# Install Docker CE + Compose plugin
ansible-playbook -i inventory/hosts.yml playbooks/docker.yml

# Clone / pull git repositories (configure git_repos in host_vars first)
ansible-playbook -i inventory/hosts.yml playbooks/git.yml

# Set up WireGuard VPN (run keygen.yml first — see "Setting up WireGuard VPN" below)
ansible-playbook -i inventory/hosts.yml playbooks/wireguard.yml

# filebrowser (see "filebrowser" below)
ansible-playbook -i inventory/hosts.yml playbooks/filebrowser.yml

# Mount block devices (configure storage_mounts in host_vars first)
ansible-playbook -i inventory/hosts.yml playbooks/storage.yml

# Install or update the signed release executor (allowlist, Compose manifests, timer)
ansible-playbook -i inventory/hosts.yml playbooks/uye-deploy.yml

# First Postgres install: add infra-postgres to the executor allowlist, create the
# server-only secrets, provision tenants and verify an initial backup.
ansible-playbook -i inventory/hosts.yml playbooks/postgres.yml

# Other executor-managed services (see "Signed release executor" below)
ansible-playbook -i inventory/hosts.yml playbooks/observability.yml
ansible-playbook -i inventory/hosts.yml playbooks/telemetry.yml
ansible-playbook -i inventory/hosts.yml playbooks/mongodb.yml
ansible-playbook -i inventory/hosts.yml playbooks/rabbitmq.yml

# Keycloak (see "Keycloak" below for the order; asks for the first administrator)
ansible-playbook -i inventory/hosts.yml playbooks/keycloak.yml

# Invite a person into the realm uye with access to Lexikon (asks for the address)
ansible-playbook -i inventory/hosts.yml playbooks/keycloak-invite.yml

# Login gateway of the applications (see "uye-gate" below for the order)
ansible-playbook -i inventory/hosts.yml playbooks/uye-gate.yml

# Outbound mail relay (see "uye-mail" below for the order; reads the macOS Keychain)
ansible-playbook -i inventory/hosts.yml playbooks/uye-mail.yml

# Inbound mail server (see "uye-mail-server" below for the order; reads the macOS Keychain)
ansible-playbook -i inventory/hosts.yml playbooks/uye-mail-server.yml

# uyepress (first application service; see "uyepress" below for inputs and order)
ansible-playbook -i inventory/hosts.yml playbooks/uyepress.yml \
  -e uyepress_admin_password_hash='$argon2id$...' -e @../uyepress-app-env.yml

# Internet radio (see "uyeradio" below for the order and for connecting the music)
ansible-playbook -i inventory/hosts.yml playbooks/uyeradio.yml

# Alerts to Telegram and the programme scheduler (see "uyecast and tg-alerter" below)
ansible-playbook -i inventory/hosts.yml playbooks/tg-alerter.yml -e @../tg-alerter.yml
ansible-playbook -i inventory/hosts.yml playbooks/uyecast.yml

# Music catalog (see "uyecat" below for inputs and order)
ansible-playbook -i inventory/hosts.yml playbooks/uyecat.yml -e @/path/outside/repo/uyecat.yml

# Run everything at once (requires secrets/wireguard.yml)
ansible-playbook -i inventory/hosts.yml playbooks/site.yml
```

### Signed release executor

`playbooks/uye-deploy.yml` installs `/usr/local/libexec/uye-deploy`, its allowlist
(`/etc/uye-deploy/targets.json`), the fixed Compose manifests in `/etc/uye-deploy/compose/`
and the systemd timer. Every minute the executor checks each release group's `main` SHA,
verifies the cosign signature of every image (`latest` and the SHA tag must name the same
signed digest, and the image revision label must match), deploys changed services one by one
with `docker compose up -d --no-deps`, waits for health and restores the previous signed
digest when a check fails. It has no remote command channel; CI never reaches the server.

A playbook that uses the role stops before changing anything if it would drop an installed group
from `targets.json`, for example when the checkout is behind `origin/main`. To remove a group on
purpose, set its flag to `false` and add `-e uye_deploy_remove_groups=<group>` (comma-separated).
Its containers keep running, but are no longer updated.

Release groups, in reconcile order, each enabled by an inventory flag (`host_vars`):

| Group | Flag | Services | Hook after acceptance |
|---|---|---|---|
| infra-postgres | `uye_deploy_postgres_enabled` | postgres, postgres-backup | tenant provision (blocking: failure rolls back) |
| uye-mail | `uye_deploy_uye_mail_enabled` | uye-mail (outbound mail relay) | none |
| uye-mail-server | `uye_deploy_uye_mail_server_enabled` | uye-mail-server (inbound mail, repository uye-mail) | none |
| infra-keycloak | `uye_deploy_keycloak_enabled` | keycloak (keycloak-config is verified and pulled only) | `uye-keycloak-sync` |
| infra-observability | `uye_deploy_observability_enabled` | alertmanager, prometheus, loki, tempo, grafana | none |
| infra-telemetry | `uye_deploy_telemetry_enabled` | docker-proxy, alloy-gateway, docker-stats, alloy-node | none |
| infra-mongodb | `uye_deploy_mongodb_enabled` | mongo-backup (mongod: see below) | `uye-mongodb-sync` |
| infra-rabbitmq | `uye_deploy_rabbitmq_enabled` | rabbitmq | `uye-rabbitmq-sync` |
| infra-edge | always | nginx | none |
| infra-portainer | always | portainer | none |
| tg-alerter | `uye_deploy_tg_alerter_enabled` | tg-alerter, Grafana's alerts to Telegram (`deploy.yml` workflow) | none |
| uyepress | `uye_deploy_uyepress_enabled` | uyepress-server, uyepress-client (`deploy.yml` workflow) | none |
| uyeradio | `uye_deploy_uyeradio_enabled` | uyeradio-icecast, uyeradio-server, uyeradio-liquidsoap, uyeradio-client (`deploy.yml` workflow) | none |
| uyecast | `uye_deploy_uyecast_enabled` | uyecast-server, uyecast-client (`deploy.yml` workflow) | none |
| uyecat | `uye_deploy_uyecat_enabled` | uyecat-server, uyecat-worker (both the server image), uyecat-client (`deploy.yml` workflow) | none |
| proxy-service | `uye_deploy_proxy_service_enabled` | proxy-service (`deploy.yml` workflow) | none |
| infra-trawl | `uye_deploy_trawl_enabled` | trawl, the browser-backed page fetcher | none |
| uye-gate | `uye_deploy_uye_gate_enabled` | uye-gate, the login gateway (`deploy.yml` workflow) | none |
| filebrowser | `uye_deploy_filebrowser_enabled` | filebrowser (LAN/VPN file browser, repository filebrowser-setup) | none |
| lexikon | `uye_deploy_lexikon_enabled` | Lexikon backend and web (`deploy.yml` workflow) | none |
| shm | `uye_deploy_shm_enabled` | SHM API and web (`deploy.yml` workflow) | none |
| navidrome-hub | `uye_deploy_navidrome_enabled` | static (icons, login background), navidrome | none |
| plex-hub | `uye_deploy_plex_enabled` | plex, exporter | none |

Sync hooks run after the release is accepted. A failure marks the group
`error` with `reason: "user sync failed: ..."` in `/run/uye-deploy/status.json` and makes the
executor exit non-zero, but never rolls the image back. The role creates volumes and networks
with the names Compose used before (`infra-observability_prometheus-data`, `mongo-net`, ...),
so existing data is reused. Every external resource is declared once in `uye_deploy_volumes` /
`uye_deploy_networks` (`roles/uye_deploy/vars/main.yml`) with an `owner` release group;
`tests/test_resources.py` keeps the list equal to the manifests. New resources get
`uye.owner` and `uye.managed-by` labels (existing ones are only reported, Docker cannot relabel).
`create: false` entries (edge certs, portainer data and network) must already exist and are
asserted, not created. Postgres resources are created by `postgres.yml` after the release group
verifies. Telemetry manifests are rendered from templates with the host's
`docker` and `systemd-journal` GIDs.

**First install order:** `uye-deploy.yml`, then `postgres.yml`, `keycloak.yml` (needs its tenant and
the telemetry group enabled; see below), `observability.yml` (Grafana needs Keycloak's network and
client secret), `telemetry.yml` (needs observability's ingest network), `mongodb.yml`, `rabbitmq.yml`,
`uyepress.yml` (needs the uyepress Postgres tenant). `uye-mail.yml` needs Keycloak and telemetry; see
"uye-mail" for its order with infra-keycloak. `uye-mail-server.yml` comes after it. `uye-gate.yml` comes after `keycloak.yml`,
`uyeradio.yml` after `uye-gate.yml`. `tg-alerter.yml` and `uyecast.yml` follow "uyecast and tg-alerter",
`uyecat.yml` follows "uyecat". Each
service playbook enables its group, runs the executor for that group and fails unless the
result is `ok`. Status of every group: `cat /run/uye-deploy/status.json`.

**A changed manifest or environment.** The executor recreates a service only when its image changes.
A playbook installs a new manifest under `/etc/uye-deploy/compose/`, but a running container keeps the
old one until the next release. For uye-gate, the Lexikon backend, the uyepress server,
uyeradio, uyecast, uyecat, tg-alerter, Grafana, Alertmanager, uye-mail-server, filebrowser and postgres-backup `tasks/recreate.yml` closes this gap: when the manifest differs from the one the container was started
with, or the environment file changed, any playbook with the role recreates the container with the same
signed digest.

**Secrets** live in `/etc/uye-deploy/secrets/` (root, 0600; the directory is 0710 for the
Postgres tenant job group). Ansible generates each missing value once with
`openssl rand -hex 32` and never overwrites an existing one:

| File | Contents |
|---|---|
| `postgres-tenants.env`, `postgres-superuser` | Postgres superuser and tenant passwords |
| `postgres-offsite/` | only with offsite copies: `access_key_id` and `secret_access_key` of the storage, copied from the Keychain of the control machine by `postgres.yml`, and `ca.pem` |
| `pgbouncer/userlist.txt` | Derived app-role passwords, root-owned and readable by the pooler group |
| `grafana-admin-password`, `grafana-secret-key` | one hex value each, passed to Compose secrets through the executor's process environment |
| `grafana-tg-alerter-secret` | one hex value, Grafana's fourth Compose secret, Alertmanager's only one and the source of `TG_ALERTER_WEBHOOK_SECRET` |
| `keycloak.env` | `KC_DB_PASSWORD` (tenant owner password), `KC_BOOTSTRAP_ADMIN_CLIENT_SECRET` |
| `keycloak-config.env` | realm configuration job: `KC_BOOTSTRAP_ADMIN_CLIENT_{ID,SECRET}`, `UYE_CONFIG_CLIENT_SECRET`, `GRAFANA_CLIENT_SECRET`, `LEXIKON_CLIENT_SECRET`; optional: `UYEPRESS_CLIENT_SECRET` (only with the Keycloak login of uyepress), `UYERADIO_CLIENT_SECRET` (only with uyeradio), `UYECAST_CLIENT_SECRET` (only with uyecast), `UYECAT_CLIENT_SECRET` (only with uyecat), `TURNSTILE_SITE_KEY`, `TURNSTILE_SECRET_KEY`, `GOOGLE_CLIENT_{ID,SECRET}`, whose secrets `keycloak.yml` copies from the Keychain of the control machine |
| `grafana-oauth-client-secret` | one hex value, the source of `GRAFANA_CLIENT_SECRET` above and Grafana's third Compose secret |
| `uye-mail/sasl_passwd` | Brevo SMTP login and key, copied from the Keychain of the control machine by `uye-mail.yml` |
| `uye-mail-server/password` | SHA512-CRYPT hash of the mailbox password, made on the control machine by `uye-mail-server.yml`; optional and not managed: `uye-mail-server/aliases` |
| `mongodb.env` | `MONGO_ROOT_USERNAME=root`, `MONGO_ROOT_PASSWORD` |
| `mongodb-users.env` | `MONGO_USER_<NAME>` per `infra-mongodb/mongodb/users/<name>.json` |
| `rabbitmq.env` | `RABBITMQ_ADMIN_USER=admin`, `RABBITMQ_ADMIN_PASSWORD` |
| `rabbitmq-users.env` | `RABBITMQ_USER_<NAME>` per `infra-rabbitmq/rabbitmq/users/<name>.user` |
| `edge.env` | rendered from inventory |
| `navidrome.env` | `ND_PASSWORDENCRYPTIONKEY`, copied once from the former checkout and never generated: another key makes the stored passwords unreadable (keep a copy outside the server) |
| `plex/token` | the Plex server's own token for the exporter, written by `plex.yml` |
| `proxy-service.env` | proxy-service settings: DSNs from the tenant passwords and `APP_ENCRYPTION_KEY` (generated once; keep a copy outside the server) |
| `uye-gate.env` | uye-gate settings: DSNs from the tenant passwords, `LEXIKON_CLIENT_SECRET` and the optional `UYEPRESS_CLIENT_SECRET`, `UYERADIO_CLIENT_SECRET`, `UYECAST_CLIENT_SECRET` and `UYECAT_CLIENT_SECRET` copied from `keycloak-config.env`, and `APP_ENCRYPTION_KEY` (generated once) |
| `uyepress.env` | uyepress server settings: DSNs from the tenant passwords, session secret, admin hash, app tokens (see below) |
| `uyecast.env` | uyecast server settings: DSNs from the tenant passwords, the broker URL and, only when enabled, the catalogue DSN |
| `uyecat.env` | uyecat server and worker: runtime DSN, the messages secret, fixed settings, and the Spotify app, Discogs token and optional Bandcamp cookies from the operator |
| `uyecat-server.env` | uyecat server only: DSN of the schema owner and the API settings |
| `uyecat-notify-secret` | generated once; `UYECAT_NOTIFY_SECRET` of uyecat and `TG_ALERTER_MESSAGES_SECRET` of tg-alerter |
| `tg-alerter.env` | `TG_ALERTER_WEBHOOK_SECRET` (copy), `TG_ALERTER_MESSAGES_SECRET` (only with uyecat), `TG_ALERTER_BOT_TOKEN`, `TG_ALERTER_CHAT_ID` and optional `TG_ALERTER_MESSAGE_THREAD_ID` and `TG_ALERTER_HEARTBEAT_URL` from the operator |
| `uyeradio.env` | uyeradio server settings: DSNs from the tenant passwords, the broker URL and `UYERADIO_STREAM_SECRET` (generated once) |
| `uyeradio-icecast.env` | `UYERADIO_ICECAST_SOURCE_PASSWORD`, `UYERADIO_ICECAST_ADMIN_PASSWORD` |
| `uyeradio-liquidsoap.env` | copies of the source password and the stream secret from the two files above |

User specs are copied as root-owned snapshots from the control machine's sibling checkouts
(`../infra-mongodb/mongodb/users/*.json` to `/etc/uye-deploy/mongodb/users/`,
`../infra-rabbitmq/rabbitmq/users/*.user` to `/etc/uye-deploy/rabbitmq/users/`); those
checkouts must exist next to `infra-ansible`. Removing a spec removes its snapshot but never
drops the user. To add a user, commit the spec in the service repo and rerun
`uye-deploy.yml` (or the service playbook): Ansible seeds its password, the next executor
cycle creates it. Read a password on the server with
`sudo grep MONGO_USER_ORDERS_API /etc/uye-deploy/secrets/mongodb-users.env`.

**mongod** is never restarted by the executor. The executor accepts the signed digest for
`mongo-backup`; `playbooks/mongodb.yml` starts mongod with that same digest when it is not
running, fills the replica-set keyfile volume once, runs `rs.initiate()` once and syncs users.
To upgrade mongod to the accepted digest:

```bash
ansible-playbook -i inventory/hosts.yml playbooks/mongodb.yml -e mongodb_upgrade=true
```

### Offsite copies of the Postgres backups

`postgres-backup` can send every complete backup run, encrypted, to an S3 storage of your own. It is off
until its settings exist, and then this role neither changes the manifest nor restarts the container.
[infra-postgres, "Offsite copies"](https://github.com/uye-ltd/infra-postgres/blob/main/docs/offsite-backup.md)
says how to make the key pair and the storage, how to restore, and which secrets of this server a restore
needs besides the copy.

To connect a storage:

1. Make the `age` key pair and the bucket with its write-only key as described there.
2. Put the public values into `host_vars`:

   ```yaml
   uye_deploy_postgres_offsite_endpoint: https://s3.example.org   # HTTPS only, port optional
   uye_deploy_postgres_offsite_bucket: postgres-backups
   uye_deploy_postgres_offsite_age_recipient: age1pq1...
   # Optional: _region (us-east-1), _prefix (postgres), _ca (PEM certificate of a private CA)
   ```
3. Store the write-only key in the login Keychain of the control machine. Each command asks for the value,
   twice, and shows nothing; `-w` must stay the last option:

   ```bash
   security add-generic-password -U -a uye-postgres -s uye-postgres-offsite-access-key -w
   security add-generic-password -U -a uye-postgres -s uye-postgres-offsite-secret-key -w
   ```
4. Run `postgres.yml` (`--check --diff` first). It recreates only `postgres-backup`, takes a backup, sends
   it together with the local runs of the last 14 days and fails if the storage refuses them.

After that the container sends each run within the hour and tries again every hour. Wrong settings stop the
playbook; Postgres and the local backups go on. To rotate the key, repeat step 3 and run `postgres.yml`. To
switch the copies off, empty the values and run it again; this also removes the key from the server.

An infra-postgres image without this feature ignores the settings, and an image with it does nothing without
them, so the two releases can come in any order. Set the values only when both are installed.

### Keycloak

Compose project `infra-keycloak`, single sign-on at `https://auth.uye.rocks`. The runtime contract
is in the [infra-keycloak README](https://github.com/uye-ltd/infra-keycloak#runtime-contract).
Networks: `auth-net` (internal; clients call `http://keycloak:8080`), `keycloak-egress` (outbound
calls and `127.0.0.1:8016` for infra-edge), `postgres-net`, `telemetry-net` (metrics on 9000) and
`mail-net` (internal; outgoing mail to `uye-mail:25`).
It connects directly to `postgres:5432` as `keycloak_owner`, because it migrates its own schema.

After each accepted release the executor runs `/usr/local/libexec/uye-keycloak-sync`. It runs
`keycloak-config bootstrap` by the accepted digest when the digest or a secret changed, or when the
last run did not succeed. The last success is recorded in
`/var/lib/uye-deploy/keycloak-sync.applied` as a hash. A failure shows up in `status.json` as
`user sync failed: keycloak sync failed: ...`, does not roll Keycloak back, and is retried on the
next cycle. The job's full output is in Loki while the container log is collected.

Order for the first install:

1. infra-keycloak is released and both GHCR packages are public; the playbook checks this first.
2. Merge `infra-postgres/postgres/tenants/keycloak.conf`, update that checkout, run `postgres.yml`.
3. `edge-prepare.yml` (certificate) and `wireguard.yml` (DNS).
4. `keycloak.yml` in a terminal. After the release it asks for the first administrator's username,
   email and temporary password; empty answers skip this. Do not pass them with `-e`. An existing
   user is left unchanged. Without a terminal the questions are skipped, so the step can be
   repeated later.
5. Set `uye_deploy_keycloak_enabled: true` in `host_vars` (done for `uye-home`). On a new host keep
   it `false` until then: enabling the group without its tenant stops every playbook that uses the
   role, and listing it without published images makes every executor cycle fail. Once Keycloak is
   installed it must be `true`, or any other `uye_deploy` playbook stops instead of dropping the group
   from `targets.json`.
6. Merge the infra-edge site, then set up the Grafana login below.

Grafana login: the client secret and `auth-net` come from this group, so `uye_deploy_observability_enabled`
requires `uye_deploy_keycloak_enabled`. The executor recreates a service only when its image changes.
Therefore run `observability.yml` first, which installs the manifest without touching the running
Grafana, and only then merge the infra-observability image that turns the login on. After
replacing the secret file, run `keycloak.yml` (it updates the realm); Grafana reads the new value
only when it is recreated, and until then only the local admin can log in.

`LEXIKON_CLIENT_SECRET` is generated here and read by uye-gate from the same file. The hook demands
exactly the keys it knows, so its key list and `keycloak-config.env` change in one run. An image that
does not know a key ignores it; an image that needs a missing one fails without touching Keycloak.
Therefore run `keycloak.yml` first and merge the infra-keycloak release that needs a new secret second.
If the executor runs between the two steps of the playbook, the group reports
`unexpected or missing keys` once and recovers in the next cycle.
`UYEPRESS_CLIENT_SECRET` is optional: it exists only while `uye_deploy_uyepress_keycloak_login` is on, and
without it the job switches the client `uyepress` off. `UYERADIO_CLIENT_SECRET` and the client `uyeradio`
follow `uye_deploy_uyeradio_enabled` in the same way, `UYECAST_CLIENT_SECRET` and the client `uyecast`
`uye_deploy_uyecast_enabled`.

**Inviting a person.** `keycloak-invite.yml`, in a terminal, asks for the email and nothing else. It
creates the user in the realm `uye`, grants `access` to Lexikon and lets Keycloak send a mail with a link
that verifies the address and sets the password. It works for 3 days. Repeat the playbook to send the
mail again; the older link then stops working, and someone who has finished keeps the account and gets no
mail. An account whose address was never verified is removed and created again, because somebody else may
have registered it. The playbook does not write the address to a file on the server or print it. Do not
pass it with `-e`.

**Turnstile and Google.** Both are off until their keys exist. The
[infra-keycloak README](https://github.com/uye-ltd/infra-keycloak#keys-of-cloudflare-and-google) says how to
create them. The site key and the client ID are public and go into `host_vars`:

```yaml
uye_deploy_keycloak_turnstile_site_key: <site key>
uye_deploy_keycloak_google_client_id: <client ID>
```

The secrets go into the login Keychain of the control machine. Each command asks for the value, twice, and
shows nothing; `-w` must stay the last option:

```bash
security add-generic-password -U -a uye-keycloak -s uye-keycloak-turnstile-secret -w
security add-generic-password -U -a uye-keycloak -s uye-keycloak-google-client-secret -w
```

Then run `keycloak.yml` (`--check --diff` first). It copies the secrets into `keycloak-config.env`, and the
hook applies the realms with them. One feature works without the other. Without access to an item, and in
every other playbook, the installed secret stays. To rotate a key, repeat its command and run `keycloak.yml`.
To switch a feature off, empty its public value and run `keycloak.yml`. While registration is open, the job
refuses to run without the Turnstile keys: the group then reports
`bootstrap exited 1, last message: registration is on, ...`, and Turnstile stays on.

This helper and an infra-keycloak release without these features work together in both directions, so the
two can be merged in any order. Set the values only when both are installed: an older image ignores them.
An older helper refuses a file that has them, so empty both values before you go back to one.

`-e keycloak_force_bootstrap=true` applies the realms again when nothing changed, for example after
restoring the database. Do not change `UYE_CONFIG_CLIENT_SECRET` by itself; follow "Recovery" in
the infra-keycloak README.

### filebrowser

Compose project `filebrowser`, built by [filebrowser-setup](https://github.com/uye-ltd/filebrowser-setup).
It serves `/data` on `127.0.0.1:3001` behind infra-edge (LAN and VPN only). Upstream is archived and
gets no security fixes, so the container runs without capabilities and sees only `/data` and its
database, `/var/lib/filebrowser/database/filebrowser.db`. Users and passwords live in that database.

First run of `filebrowser.yml` (`--check --diff` first):

1. The signed image must be published and the GHCR package public; the playbook checks this.
2. Set `FILEBROWSER_ADMIN_PASSWORD` (at least 12 characters): a server without a database gets a new one
   with the user `admin`.
3. Set `uye_deploy_filebrowser_enabled: true` in `host_vars`. Until then any other `uye_deploy`
   playbook stops instead of dropping the group from `targets.json`.

The executor rolls back images, not data: copy the database before changing the filebrowser version.

### uye-mail

Compose project `uye-mail`, the outbound mail relay (Postfix through Brevo). The runtime contract is in
the [relay README](https://github.com/uye-ltd/uye-mail/tree/main/relay). It has no published port:
clients send to `uye-mail:25` over `mail-net` (internal, `172.22.2.0/24`). `mail-egress` is its way
out, `telemetry-net` carries metrics. The queue is in the volume `uye-mail_spool`.

`mail-net` belongs to the infra-keycloak group, because Keycloak's manifest names it. The role creates
networks before it installs manifests, so Keycloak can be recreated at any time, whether or not
uye-mail is installed.

The Brevo SMTP login and key are the account and password of the item `uye-mail-brevo-smtp` in the
login Keychain of the control machine. `uye-mail.yml` reads them there and writes them to
`/etc/uye-deploy/secrets/uye-mail/sasl_passwd`. Without access to the item, and in every other
playbook, the installed file stays. To rotate the key, update the Keychain item and run `uye-mail.yml`;
it recreates the relay when the file changed.

Order for the first install:

1. uye-mail is released and its GHCR package `uye-mail-relay` is public; the playbook checks this first.
2. `uye-mail.yml` (`--check --diff` first). It also installs Keycloak's new manifest and creates
   `mail-net`. The running Keycloak is not touched.
3. Set `uye_deploy_uye_mail_enabled: true` in `host_vars`. Until then any other `uye_deploy` playbook
   stops instead of dropping the group from `targets.json`.
4. Merge the infra-keycloak release with the mail settings. The new image makes the executor recreate
   Keycloak with the new manifest, on `mail-net`, and only then the hook applies the realms. If it is
   merged before step 2, Keycloak runs, but no mail leaves it until its next release.

### uye-mail-server

Compose project `uye-mail-server`, the inbound mail server with the mailbox `admin@uye.rocks`. The runtime
contract, the mail rules and the settings of the mail program are in the
[server README](https://github.com/uye-ltd/uye-mail/tree/main/server). It comes from the same repository
as the relay but is a release group of its own, so a failed update of one never rolls back the other.

| Way in | Published by | Who can connect |
|---|---|---|
| 25 | Docker, IPv4 | the internet. Docker bypasses ufw, so `ufw status` does not show it and no ufw rule can close it |
| 993 and 465 | infra-edge with TLS, to `127.0.0.1:10993` and `:10465` | the home network and the VPN, not its guests (`ufw_rules`) |

`mail-inbound` (`172.22.4.0/24`) carries the published ports, DNS and spam checks; `mail-net` leads to the
relay, `telemetry-net` carries metrics. Mail and state are in the volumes `uye-mail-server_mail` and
`uye-mail-server_state`.

**First install.** Every step can be repeated; run each playbook with `--check --diff` first.

1. uye-mail is released and its GHCR package `uye-mail-server` is public; the playbook checks this.
2. Store the mailbox password in the login Keychain of the control machine. It needs at least 12
   characters: letters, digits, spaces and ASCII punctuation without a backslash. The command asks for it
   twice and shows nothing; `-w` must stay the last option:

   ```bash
   security add-generic-password -U -a admin@uye.rocks -s uye-mail-admin-password -w
   ```
3. `uye-mail-server.yml`. The host inventory already turns the group on, so until this step has put the
   password on the server, every other `uye_deploy` playbook stops with "password is missing".
   `postgres.yml` would stop after it has stopped the executor timer. It also recreates filebrowser once,
   to hide the backups.
4. `edge-prepare.yml` adds `mail.uye.rocks` to the certificate. Do this before the infra-edge release
   that listens on 465 and 993.
5. Only the names in the LAN and VPN resolvers, then only the firewall rules. A full `wireguard.yml` is
   not needed:

   ```bash
   ansible-playbook -i inventory/hosts.yml playbooks/wireguard.yml --tags dns
   ansible-playbook -i inventory/hosts.yml playbooks/bootstrap.yml --tags ufw
   ```
6. After the tests inside the home network, forward TCP port 25 on the router to port 25 of the server
   and change the DNS records:

   | Record | Value |
   |---|---|
   | `A mail` | the same address as `press`; DNS only, not proxied |
   | `MX @` | `10 mail.uye.rocks`, instead of the records of the old provider |
   | `TXT @` (SPF) | remove the old provider a week later |

**Password.** Only a hash leaves the control machine, and it reuses the installed salt, so a run with the
same password changes nothing. To change the password, update the Keychain item with the command above
and run `uye-mail-server.yml`; it recreates the container. Without access to the item the installed hash
stays.

**Aliases.** `privacy`, `postmaster` and `abuse` always exist. Further names are private, so Ansible does
not manage them: write them, one per line and without the domain, into
`/etc/uye-deploy/secrets/uye-mail-server/aliases` (root, 0600) on the server and restart the container.

**Unknown addresses** reach `admin@` at first. To refuse them, set `CATCH_ALL: "off"` in
`files/compose/uye-mail-server.yml`, merge and run `uye-mail-server.yml`. Look through the mail of the
first month before that and add the addresses that are still in use as aliases.

**Backup.** `uye-mail-server-backup.timer` writes all mail and state every night at 03:30 UTC to
`/data/.mail-backups/uye-mail-server-<time>.tar.gz` (root only; the directory is hidden in filebrowser).
Archives older than 14 days are removed after a successful run. An unmounted `/data`, or an empty or
incomplete archive, is an error. Every run is in the journal of `uye-mail-server-backup.service` (in
Loki `{job="journal", unit="uye-mail-server-backup.service"}`). The time of the last success is
`uye_mail_server_backup_newest_timestamp_seconds` in `/var/lib/node-exporter/uye-mail-server-backup.prom`,
0 if there was none. It reaches Prometheus only when alloy-node reads that directory (`textfile` in
infra-telemetry).

**Restore**, on the server. It replaces all current mail. The executor would start the container again, so
its timer stops first:

```bash
sudo systemctl stop uye-deploy.timer uye-mail-server-backup.timer
sudo flock /var/lib/uye-deploy/lock true   # waits for a running cycle
c=uye-mail-server-uye-mail-server-1
image=$(docker inspect --format '{{.Config.Image}}' $c)
docker stop $c && docker rm $c
for v in uye-mail-server_mail uye-mail-server_state; do
  docker volume rm $v
  docker volume create --label uye.owner=uye-mail-server --label uye.managed-by=infra-ansible $v
done
sudo gzip -dc /data/.mail-backups/uye-mail-server-<time>.tar.gz | docker run --rm -i --network none \
  -v uye-mail-server_mail:/var/mail -v uye-mail-server_state:/var/mail-state "$image" restore
sudo systemctl start uye-deploy.timer uye-mail-server-backup.timer   # the executor starts the server
```

The archive contains the queue. If it is old, read "Backup and restore" in the server README first:
outgoing messages that waited then are sent again.

**Way back.** Restore the old MX records first and remove the port forwarding; senders repeat for days,
so nothing is lost. To remove the server, set `uye_deploy_uye_mail_server_enabled: false`, run
`uye-deploy.yml -e uye_deploy_remove_groups=uye-mail-server`, then on the server
`sudo systemctl disable --now uye-mail-server-backup.timer` and
`docker stop uye-mail-server-uye-mail-server-1`. The volumes and the archives stay.

### uyepress

Compose project `uyepress`, reconciled after infra-postgres and infra-edge. Networks:
`uyepress-net` (internal: client to server only), `uyepress-public` (client only; carries
`127.0.0.1:8012`, since Docker does not publish ports of containers attached only to internal
networks) and `uyepress-egress` (server only; outbound Telegram, Spotify and uyedig calls).
The server also joins `postgres-net` and is never published. Volume `uyepress_data` is `/data`.

`/etc/uye-deploy/secrets/uyepress.env` (root, 0600) is built on the server by
`roles/uye_deploy/tasks/uyepress.yml` on every role run with the group enabled:

- DSNs, `UYEPRESS_ENVIRONMENT`, `UYEPRESS_PUBLIC_BASE_URL`, `UYEPRESS_ALLOWED_HOSTS` and
  `UYEPRESS_DATA_DIR` are rewritten every run; the DSN passwords come from
  `TENANT_UYEPRESS_{OWNER,APP}_PASSWORD` in `postgres-tenants.env` and never leave the server.
- `UYEPRESS_AUTH__SESSION_SECRET` is generated once and never rotated.
- `UYEPRESS_AUTH__ADMIN_PASSWORD_HASH` (argon2id) is written from
  `-e uyepress_admin_password_hash=...` when given; required before the first release.
- App secrets come from `-e @file` holding `uyepress_app_env: {UYEPRESS_TELEGRAM__BOT_TOKEN: ...,
  UYEPRESS_SPOTIFY__CLIENT_SECRET: ...}`; each given key is written, others are kept. Keep the
  file outside the repository. Delete a key by editing the file on the server.

When the file or the manifest changes and the server is already deployed, the role recreates the
server once with the same signed digest under the executor lock.

Order: merge `infra-postgres/postgres/tenants/uyepress.conf` and run `postgres.yml`, then
`uyepress.yml` (it reruns the Postgres release so the tenant is provisioned, then applies
uyepress and requires `ok`). infra-edge proxies `press.uye.rocks` to `127.0.0.1:8012`.

**Login through Keycloak.** `uye_deploy_uyepress_keycloak_login: true` in `host_vars` prepares the admin area
for Keycloak and uye-gate. It needs the Keycloak, uye-gate and Lexikon groups, and an infra-keycloak and a
uye-gate release that know the client and the level of its logins. One run of any playbook with the role, best
`keycloak.yml`:

1. installs the new `uye-keycloak-sync`, then creates `UYEPRESS_CLIENT_SECRET` in `keycloak-config.env`; an
   older helper refuses that key;
2. adds the issuer and the internal address of Keycloak to `uyepress.env`, connects the server to `auth-net` and
   `gate-net` and recreates it once. The site answers, but its API is away for some seconds;
3. adds the site `uyepress` to `uye-gate.env`, whole or not at all, and recreates uye-gate once. Logins and the
   API of Lexikon are away for some seconds;
4. applies the realms, which switches the client `uyepress` on. Keycloak does not restart.

Browsers still reach the server directly until infra-edge sends `/auth/` and `/api/` to uye-gate. Merge that
last. The admin password works before and after it.

Way back: revert infra-edge first. Then set the flag to `false` and run
`keycloak.yml -e uye_deploy_remove_groups=uyepress-keycloak-login`. It removes everything above, the secret
included, and recreates the server and the gate once each. Without that variable the run stops before it
changes anything: a missing flag usually means an outdated checkout. A checkout from before the flag has no such
check, so do not run one while the login is on. If it happened, a run of a current one repairs the server.

### uyeradio

Compose project `uyeradio`, the internet radio at `https://radio.uye.rocks`. The runtime contract is in
[uyeradio, "Deployment"](https://github.com/uye-ltd/uyeradio/blob/main/docs/deployment.md). Networks:
`uyeradio-net` (internal; the four containers) and `uyeradio-public` (client only; carries
`127.0.0.1:8022`). The server also joins `postgres-net`, `auth-net` (Keycloak's keys), `gate-net` (uye-gate
calls `http://uyeradio-server:8020`), `telemetry-net` (metrics on 8020, traces to `alloy-gateway`) and
`rabbitmq-net` (the exchange with uyecast, user `uyeradio`; needs the RabbitMQ group).
Volumes: `uyeradio_playlists` and `uyeradio_data` (covers and the avatar library). Neither needs a backup.

`roles/uye_deploy/tasks/uyeradio.yml` prepares on every role run with the group enabled:

- the secrets, each generated once: see the table above. No value has to be supplied by hand. Icecast,
  liquidsoap and the server each get only their own;
- `UYERADIO_CLIENT_SECRET` for Keycloak and the whole site `uyeradio` for uye-gate, both through the flag;
- `UYERADIO_BROKER__URL` with the password of `rabbitmq-users.env`;
- `/etc/uye-deploy/uyeradio/channels.json`, mounted into the server and liquidsoap;
- `/etc/uye-deploy/uyeradio/rules/playlist-rules.json` from `uye_deploy_uyeradio_playlist_rules`. The server
  reads it at every build; do not edit it on the server, the next run replaces it.

A changed manifest, channel list or secret recreates only the containers that use it.

**The channel list** belongs to uyecast, which sends it to the radio. uyeradio's `channels/channels.json` is
only the default until the first list arrives, and is in no image. There is no copy in
this repository that could go out of date: every run fetches the checkout `../uyeradio` and takes the file
from its `origin/main`, whatever branch is checked out there; without a connection it warns and uses the last
known state. A release of uyeradio alone does not bring a changed default to the server. After such a merge run
`uyeradio.yml`.

**A release** changes the revision label and therefore the digest of all four images. The executor compares
only digests, so it recreates all four containers and the stream stops for some seconds.

Order for the first install, each playbook with `--check --diff` first:

1. Merge `infra-postgres/postgres/tenants/uyeradio.conf`, update that checkout, run `postgres.yml`. Merge
   the infra-rabbitmq release with the user `uyeradio`, update that checkout, run `rabbitmq.yml`.
2. Merge the infra-keycloak release with the client `uyeradio` and the uye-gate release with
   `/auth/register`. The client stays disabled until step 5.
3. Push `main` of uyeradio, wait for its CI and make the four GHCR packages public.
4. Merge this repository's change, update the checkout, run `edge-prepare.yml` (certificate).
5. `uyeradio.yml`. It recreates uye-gate once, so logins and the API of Lexikon and uyepress are away for
   some seconds. It requires `ok`, a server that reaches its database and at least one channel at
   `http://127.0.0.1:8022`.
6. Import the avatar library (below) and open the registration; the order is in uyeradio, "Deployment".
7. Create the DNS record of `radio.uye.rocks`, then merge the infra-edge site last. This opens the site.

**Avatar library.** The pictures are in no repository. With their directory on the control machine, once:

```bash
ansible-playbook -i inventory/hosts.yml playbooks/uyeradio-avatars.yml -e uyeradio_avatars=/path/to/avatars
```

It copies them to a temporary directory on the server, imports them in the running server image without a
network and removes the copy. Running it again changes nothing.

**Connecting the music.** Not done yet: which folders feed which channel is undecided. Without music the
channels play a fallback sound and everything else works. No release is needed later, only `host_vars`:

1. Name the directories. They appear in both containers as `/music/<last part of the path>`, read-only. Files
   and directories must be readable by everyone or by uid 10001.

   ```yaml
   uye_deploy_uyeradio_music_paths: [/data/russian_ark, /data/terra_incognita]
   ```
2. Give each channel its folders below `/music`. The keys are channel slugs; the playlist
   build fails for a slug that the radio does not have. A channel without a rule needs no directory.

   ```yaml
   uye_deploy_uyeradio_playlist_rules:
     <slug>:
       include: ["russian_ark/<folder>"]
       exclude: ["*/samples/*"]
   ```
3. Run `uyeradio.yml`. New mounts recreate the server and liquidsoap once; changed rules recreate nothing.
   The run stops if uid 10001 cannot read the music, then builds the playlists and prints the result for
   each channel. `empty` means that no file matched; a wrong `include` fails the run and keeps the old playlist.

Way back: revert infra-edge first. Then set the flag to `false` and run `keycloak.yml` with
`-e uye_deploy_remove_groups=uyeradio`: it removes the site from uye-gate and the client secret, which
switches the client off. The containers keep running until `sudo docker compose -p uyeradio down` on the
server; the volumes stay.

### uyecast and tg-alerter

**uyecast** is the programme scheduler of the radio at `https://cast.uye.rocks`, for the VPN and the LAN.
Runtime contract: its `docs/deployment.md`. Networks: `uyecast-net` (internal; client and server),
`uyecast-public` (client only; carries `127.0.0.1:8018`), and for the server `postgres-net`, `auth-net`,
`gate-net`, `telemetry-net` (metrics on 8030 as job `uyecast`) and `rabbitmq-net`. No volumes; back up the
database `uyecast`, which also holds the covers. `uye_deploy_uyecast_catalog_enabled` gives the server the
schema `published` of the database `uyecat`, read as `uyecast_app`. The server of uyecat creates that schema
at start; it is off until uyecat has built its catalog once (see "uyecat").

The images are `ghcr.io/uye-ltd/uyecast-{server,client}`, built and signed by `uye-ltd/uyecast`.

**tg-alerter** posts the alerts of Grafana and Alertmanager to one Telegram chat. It publishes no port: Grafana calls
`http://tg-alerter:8000/grafana` on `tg-alerter-net` (internal, owned by the observability group, so Grafana
starts without tg-alerter), and `tg-alerter-egress` reaches Telegram, at an address fixed in its manifest: the
one from DNS does not answer from the home network. Both sides get the webhook secret from
`/etc/uye-deploy/secrets/grafana-tg-alerter-secret`. The bot token and the chat id come from a file outside
the repository, needed on the first run:

```yaml
tg_alerter_app_env:
  TG_ALERTER_BOT_TOKEN: "<token>"
  TG_ALERTER_CHAT_ID: "<chat id>"
  # Optional and secret: an external monitor's URL, requested while Telegram is reachable. Alertmanager's
  # always-firing Watchdog alert drives the requests, so their absence also means a broken alert path.
  TG_ALERTER_HEARTBEAT_URL: "<url>"
```

It keeps its state in the volume `tg-alerter_data` (`/data/state.db`) and shows times in `Europe/Moscow`
(`TG_ALERTER_TIMEZONE` in its manifest). Alertmanager (`ghcr.io/uye-ltd/alertmanager`, a member of the
observability group) takes Prometheus's alerts on `observability-net` and posts them on `tg-alerter-net` with
the same webhook secret. It publishes no port and keeps its data in `infra-observability_alertmanager-data`.

**Rollout across the repositories**, each playbook with `--check --diff` first. Update the sibling checkouts
before a playbook. The flag of uyecast is on in `host_vars`, so once this repository is updated every playbook
with the role needs steps 1 to 4; until then run the playbooks from the previous `main`. tg-alerter does not
hold up the rest: its flag stays off until step 11.

1. Images: push `main` of uyecast, wait for CI, make both GHCR packages public.
2. Tenants: merge infra-postgres `uyecast.conf` and `uyecat.conf`, run `postgres.yml`.
3. RabbitMQ: merge the infra-rabbitmq release with the topology and the users `uyecast` and `uyeradio`, run
   `rabbitmq.yml`.
4. Keycloak: merge the infra-keycloak release with the client `uyecast`. Its job reports `off, no secret`.
5. Merge this repository.
6. `uyecast.yml`. It also installs the inputs of uyeradio, recreates uye-gate once (logins are away for some
   seconds) and gives Grafana the webhook secret and network. It requires `ok`, a server that reaches its database and the client on `127.0.0.1:8018`.
7. uyeradio: merge its release with the broker, then run `uyeradio.yml`.
8. Edge and DNS last: `edge-prepare.yml` (certificate), `wireguard.yml --tags dns`, then merge the infra-edge
   site.
9. In Keycloak give the role `editor` of the client `uyecast` to an account that has a second factor.
10. Signed in as that editor, send the channel list and the ready days to the radio once: in the browser
    console on `https://cast.uye.rocks`, `await fetch('/api/v1/days/send', {method: 'POST'})`.
11. Alerts: push `main` of tg-alerter, make its package public, run
    `tg-alerter.yml -e @/path/outside/repo/tg-alerter.yml`, set its flag in `host_vars` to `true`, then merge
    the infra-observability release with the alert rules.

**Way back**, in reverse. Revert the infra-edge site first. uyecast: set its flag to `false` and run
`keycloak.yml -e uye_deploy_remove_groups=uyecast`; this removes the site from uye-gate and the client secret,
which switches the client off. Then `sudo docker compose -p uyecast down` on the server; the database stays.
The radio keeps the last channel list it received. tg-alerter: set its flag to `false`, run `uye-deploy.yml`
with `-e uye_deploy_remove_groups=tg-alerter`, then `sudo docker compose -p tg-alerter down`. Grafana goes on;
its alerts then reach nobody. uyeradio does without the broker if `rabbitmq-net` and `UYERADIO_BROKER__URL`
are reverted here.

#### Upgrade: Alertmanager and the state of tg-alerter

This repository must have the new catalog **before** infra-observability releases `alertmanager`. The executor
records the digests of a whole group per commit: had it accepted the new `main` with four images, adding the
fifth at the same commit would fail with `accepted SHA tag was retargeted` until another commit reached
infra-observability's `main`.

1. Release tg-alerter's `main`. Without the new settings it keeps its state in memory. Its image must create
   `/data` for its user: otherwise the new volume belongs to root and the service cannot write to it. Wait until
   `/run/uye-deploy/status.json` shows `ok` for tg-alerter at that commit; a playbook recreates the container
   with the image that already runs.
2. Check which Prometheus alerts already fire (`curl -s http://127.0.0.1:9090/api/v1/alerts` on the server):
   they reach Telegram once Alertmanager runs.
3. Merge this repository and run `tg-alerter.yml -e @/path/outside/repo/tg-alerter.yml`, `--check --diff`
   first; the file is needed only for a new value, here the heartbeat URL that step 5 tests. It creates both volumes and
   installs the catalog. Until step 4 the observability group reports an error every cycle and updates
   nothing, its containers keep running, and `observability.yml` fails: finish step 4 soon.
4. Release infra-observability's `main` (a commit that the executor has not accepted) and make the package
   `ghcr.io/uye-ltd/alertmanager` public. While it is private, the whole group stays in error. Then run
   `observability.yml`, `--check --diff` first; it must report `ok`.
5. Test the external monitor (period 10 min, grace 10 min), once it shows requests; they start after step 4.
   The executor restarts a stopped service within
   about a minute, so stop its timer first, on the server:
   `sudo systemctl stop uye-deploy.timer && sudo docker compose -p tg-alerter stop`. After about 25 minutes the
   monitor must have reported it. Then `sudo docker compose -p tg-alerter start && sudo systemctl start
   uye-deploy.timer`. No releases are deployed while the timer is stopped.

**Way back.** Alertmanager: first revert the infra-observability release and push it, then revert this
repository and run `uye-deploy.yml`. In the other order, or without a new commit, the group fails with
`accepted SHA tag was retargeted`. Between the two the group reports an error. Then
`sudo docker rm -f infra-observability-alertmanager-1`; the volume stays. tg-alerter: revert its manifest here
and run `tg-alerter.yml`; it runs without the volume, keeping state in memory. Revert its image, if needed, by
a new commit on its `main`. The heartbeat URL stays in `tg-alerter.env` until removed there by hand. Pause the
monitor after either way back: without the Watchdog it hears nothing.

### uyecat

**uyecat** collects music catalogs at `https://cat.uye.rocks`, for the VPN and the LAN. Runtime contract: its
`docs/deployment.md`. Three containers: `uyecat-server` and `uyecat-worker` are one image
(`ghcr.io/uye-ltd/uyecat-server`) with the commands `serve` and `worker`, `uyecat-client` is nginx on
`127.0.0.1:8019`. Networks: `uyecat-net` (internal; client and server), `uyecat-public` (the client's port),
`uyecat-egress` (server and worker: Spotify, Discogs, Bandcamp), and `postgres-net`, `telemetry-net` for both
(metrics on 8040 as job `uyecat`, on 8044 as job `uyecat-worker`), `auth-net` and `gate-net` for the server,
`tg-alerter-net` for the worker, and `trawl-net` for both while TRAWL is on. No volumes. infra-postgres dumps
the database `uyecat` every night; the server holds the data that cannot be collected again.

The server migrates the schema at start with the URL of the owner, which only `uyecat-server.env` holds; the
worker waits for it. A database that already has an older schema is upgraded the same way.

The first run needs a file outside the repository:

```yaml
uyecat_app_env:
  UYECAT_CLIENT_ID: "<Spotify app client id>"
  UYECAT_CLIENT_SECRET: "<Spotify app client secret>"
  UYECAT_DISCOGS_TOKEN: "<Discogs personal access token>"
  # Optional: cookies for bandcamp.com, as "name=value; ...". Remove the line from uyecat.env by hand.
  # UYECAT_BANDCAMP_COOKIES: "<cookies>"
```

The Keycloak client secret and the secret of the Telegram messages are generated on the server.

**Rollout**, each playbook with `--check --diff` first. The flag `uye_deploy_uyecat_enabled` is off in
`host_vars`, so merging changes nothing for uyecat until step 5.

1. Images: push `main` of uyecat, wait for CI, make the GHCR packages `uyecat-server` and `uyecat-client`
   public.
2. Spotify dashboard: add the redirect URI `https://cat.uye.rocks/spotify/callback`.
3. tg-alerter: release the version with `POST /messages`. An older one ignores the secret; messages then fail
   and uyecat works without them.
4. Keycloak: merge the infra-keycloak release with the client `uyecat`. Its job reports `off, no secret`.
5. Merge this repository, then `uyecat.yml -e @/path/outside/repo/uyecat.yml`. It provisions the tenant,
   writes the env files, restarts tg-alerter and uye-gate once (logins are away for some seconds), applies
   the realm configuration and installs server, worker and client. Then set
   `uye_deploy_uyecat_enabled: true` in `host_vars` and merge that: until then every other `uye_deploy`
   playbook stops instead of dropping the group.
6. Edge and DNS: `edge-prepare.yml` (certificate), `wireguard.yml --tags dns`, then merge the infra-edge site.
7. Alerts: merge the infra-observability release with the rules of uyecat.
8. In Keycloak give yourself the role `editor` of the client `uyecat`, log in at `https://cat.uye.rocks`,
   connect Spotify on the Settings page and send the test message there.
9. After the first catalog build, set `uye_deploy_uyecast_catalog_enabled: true` in `host_vars` and run
   `uyecast.yml`.

**Way back**, in reverse. Revert the infra-edge site first. Set the flag to `false` and run
`uye-deploy.yml -e uye_deploy_remove_groups=uyecat`, then `keycloak.yml` and `uye-gate.yml`, and
`sudo docker compose -p uyecat down` on the server; the database stays. A new image is rolled back by the
executor itself; to go back further, revert on `main` of uyecat and keep the migration files.

### proxy-service

Compose project `proxy-service`, reconciled after infra-postgres. Networks: `proxy-net` (internal;
a consumer joins it and calls `http://proxy-service:8000`), `proxy-egress` (proxy checks and
`127.0.0.1:8013`) and `postgres-net`. The service has no login: infra-edge serves
`proxy.uye.rocks` to the LAN and WireGuard only.

`/etc/uye-deploy/secrets/proxy-service.env` (root, 0600) is built by
`roles/uye_deploy/tasks/proxy-service.yml`. `APP_ENCRYPTION_KEY` is generated once and never
rotated. Postgres backups do not contain it, and stored proxy passwords cannot be decrypted
without it, so copy it to a password manager after the first run:
`sudo grep APP_ENCRYPTION_KEY /etc/uye-deploy/secrets/proxy-service.env`. Other values are
rewritten every run. A changed file recreates the service with the same signed digest.

Order: merge `infra-postgres/postgres/tenants/proxy-service.conf` and run `postgres.yml`, then
`edge-prepare.yml` (certificate) and `wireguard.yml` (DNS), then `proxy-service.yml`. Merge the
infra-edge site last.

### infra-trawl

Compose project `infra-trawl`, reconciled after proxy-service. Consumers join `trawl-net` (internal)
and call `http://trawl:8191/scrape`; `trawl-egress` carries the pages, `proxy-net` the fallback and
`telemetry-net` the metrics. No port is published. The API has no login and also opens internal
addresses, so only trusted services belong on `trawl-net`.

TRAWL opens a page from the server's own address first and through proxy-service after a refusal
(Tier 4). The gateway knows it as `infra-trawl-trawl`: give that service a proxy group in
`https://proxy.uye.rocks`, with "Use one proxy while it works", because a solved challenge is bound to
the address. Without a group only the fallback fails.

`uye_deploy_trawl_enabled` also puts the uyepress server on `trawl-net` and sets
`UYEPRESS_UYEDIG__TRAWL_URL` and `UYEPRESS_UYEDIG__ADAPTER_TIMEOUT`, which recreates it once.

Order for the first install: infra-trawl is released and its GHCR package is public; the service has
its proxy group; `trawl.yml` with `--check --diff`, then without. A new version of TRAWL has about
900 MB. If the executor cannot pull it in 180 seconds, run `trawl.yml` again.

### uye-gate

Compose project `uye-gate`, the login gateway of the applications. The runtime contract is in the
[uye-gate README](https://github.com/uye-ltd/uye-gate#runtime-contract). Networks: `auth-net` (Keycloak
in both directions), `gate-net` (internal; backends: `http://lexikon-api:8000`, with its Keycloak login
`http://uyepress-server:8010`, `http://uyeradio-server:8020`, `http://uyecast-server:8030` and
`http://uyecat-server:8040`), `postgres-net`,
`telemetry-net` (metrics on 8000) and `uye-gate-public` for `127.0.0.1:8017`. `gate-net` belongs to the
Lexikon group, because Lexikon's manifest names it.

`/etc/uye-deploy/secrets/uye-gate.env` (root, 0600) is built by `roles/uye_deploy/tasks/uye-gate.yml`.
`APP_ENCRYPTION_KEY` is generated once. It only protects sessions: after its loss everybody signs in
again, so it needs no copy outside the server. Other values are rewritten every run. A site with a missing value
stops the gate for all sites; a site whose backend is down answers `502` and leaves the others alone.

Order for the first install, each playbook with `--check --diff` first:

1. uye-gate is released and its GHCR package is public; the playbook checks this first.
2. Merge `infra-postgres/postgres/tenants/uye-gate.conf`, update that checkout, run `postgres.yml`.
3. `keycloak.yml` creates `LEXIKON_CLIENT_SECRET`. Then merge the infra-keycloak release with the
   Lexikon client. In the opposite order its job fails until the secret exists.
4. `uye-gate.yml`. It requires `ok` and `200` from `http://127.0.0.1:8017/ready`.
5. Set `uye_deploy_uye_gate_enabled: true` in `host_vars`. Until then any other `uye_deploy` playbook
   stops instead of dropping the group from `targets.json`.
6. Merge the infra-edge routes last.

Way back: revert the web release of Lexikon first, then the infra-edge routes: the old password form
works through the gate as well, the new login button only with the routes. If the gate itself fails,
revert infra-edge first. The gate can keep running unused. To remove it, set the flag to `false`, run `uye-deploy.yml` with
`-e uye_deploy_remove_groups=uye-gate`, then `sudo docker compose -p uye-gate down` on the server. Do
not take `LEXIKON_CLIENT_SECRET` out of `keycloak-config.env`: the hook would fail.

### Lexikon and SHM releases

The executor accepts `rwrotson/lexikon` and `rwrotson/shm` with the exact `deploy.yml`
identity on `main` and fixed image mappings. The two repositories and four GHCR
packages are public, so the executor reads them without credentials. Enable the
corresponding inventory flags after preparing the prerequisites below.

- **Lexikon** requires the `lexikon` Postgres tenant provisioned by `postgres.yml`.
  Before starting Lexikon, assign the existing `lexikon` proxy group to the
  `lexikon-backend` consumer in proxy-service. The backend forwards external
  API requests through `http://proxy-service:3128`. It uses the app role for
  requests and the owner role for migrations. Save the generated `APP_TOKEN_SECRET` from
  `/etc/uye-deploy/secrets/lexikon.env` with the backups. Supply the DeepL key through
  `uye_deploy_lexikon_deepl_api_key`. Ansible supplies the Wiktionary contact user agent
  from inventory. Run `edge-prepare.yml` for the TLS certificate and `wireguard.yml`
  for internal DNS. The edge routes the SPA to `127.0.0.1:8015`, API tokens (`Bearer lx_...`) to
  `127.0.0.1:8014` and browsers through uye-gate.
  The backend verifies Keycloak tokens itself: it needs `auth-net` for the keys and `gate-net`, where
  uye-gate finds it as `lexikon-api`, so the group requires Keycloak. `APP_KEYCLOAK__*` turn this login on.
- **SHM** uses the existing Compose project `shm`, network `shm_default` and the three
  bind paths defined in host inventory. Only `api` and `web` are signed release targets.
  For the first signed cutover, run `uye-deploy.yml` with `-e uye_deploy_timer_enabled=false`.
  Once that succeeds, stop only `api` and `web` in the legacy SHM checkout so the executor
  can adopt them without needing unsigned rollback images. Keep the legacy images and
  Compose checkout until the signed API and web are healthy. The web container publishes
  `127.0.0.1:8088` for the existing edge site.

**Lexikon without the Keycloak login.** Set `uye_deploy_lexikon_keycloak_login: false` in `host_vars` and
run `uye-deploy.yml`. It removes the two variables and recreates the backend. API tokens and passwords
go on working; sessions through uye-gate get `401`.

**Lexikon before the Keycloak login.** The executor accepts only new commits, so an old version comes
back as a revert on `main` of lexikon. The database already has the migration `0007_oidc_subject`, and an
image that does not contain it refuses to start; the executor then restores the current image. So keep
the file of that migration in the revert, and nothing else is needed. For a revert without it, on the
server:

```bash
sudo systemctl stop uye-deploy.timer   # then merge the revert and wait for its CI
sudo docker compose -p lexikon -f /var/lib/uye-deploy/rendered/lexikon-backend.yml \
  run --rm --no-deps backend alembic downgrade 0006_review_snapshots
sudo /usr/local/libexec/uye-deploy --target lexikon
sudo systemctl start uye-deploy.timer
```

The downgrade needs the current image and runs as `lexikon_owner`. The API, the macOS app included, fails
between the second and the third command. Only the links between users and Keycloak accounts are lost; the
next login restores them by verified email.

Run `sudo /usr/local/libexec/uye-deploy --target GROUP` to apply the release and
`sudo /usr/local/libexec/uye-deploy --audit-current --target GROUP` to verify what's
running. Resume the timer after the first cutover.

### Setting up the GitHub App for private repos

GitHub Apps generate short-lived tokens per run — no separate GitHub account, fine-grained permissions, and clean audit logs.

**1. Install Python dependencies on your control machine**

```bash
pip install PyJWT cryptography
```

> **macOS only:** Python on macOS doesn't trust the system certificate store, which causes `SSL: CERTIFICATE_VERIFY_FAILED` when the lookup calls the GitHub API. Fix it once by running the certificate installer that ships with Python:
> ```bash
> open "/Applications/Python 3.x/Install Certificates.command"
> ```
> Replace `3.x` with your Python version (`python3 --version`). If you're using Homebrew Python, use `certifi` instead:
> ```bash
> pip install --upgrade certifi
> export SSL_CERT_FILE=$(python3 -c "import certifi; print(certifi.where())")
> ```

**2. Create a GitHub App**

Go to your org on GitHub → Settings → Developer settings → GitHub Apps → New GitHub App.

Fill in:
- **Name**: `uye-deploy` (or similar)
- **Homepage URL**: anything (e.g. your org URL)
- **Webhook**: uncheck "Active" — not needed
- **Permissions**: Contents → Read-only (under Repository permissions)

Click "Create GitHub App". Note the **App ID** shown on the settings page.

**3. Generate a private key**

On the App settings page → "Private keys" → Generate a private key. A `.pem` file downloads automatically. Move it to your control machine:

```bash
mv ~/Downloads/uye-deploy.*.private-key.pem ~/.ssh/github-app-uye.pem
chmod 600 ~/.ssh/github-app-uye.pem
```

**4. Install the App on your repos**

On the App settings page → "Install App" → install on your org → select the private repos that need access.

**5. Find the Installation ID**

After installing, go to your org → Settings → Installed GitHub Apps → click "Configure" next to your App. The URL will look like:

```
https://github.com/organizations/<org>/settings/installations/12345678
```

The number at the end is the **Installation ID**.

**6. Configure `host_vars/<host>.yml`**

```yaml
git_github_app:
  app_id: "123456"           # from step 2
  installation_id: "12345678"  # from step 5
  key_path: ~/.ssh/github-app-uye.pem  # from step 3

git_repos:
  # Public repo — no token needed
  - repo: https://github.com/org/public-app.git
    dest: /opt/public-app
    version: main

  # Private repo — token injected at runtime
  - repo: "https://x-access-token:{{ git_app_token }}@github.com/org/private-app.git"
    dest: /opt/private-app
    version: main
    user: rwrotson
```

Ansible generates a fresh token each run from your PEM key — nothing is stored on the server.

---

## Setting up infra-edge (reverse proxy + HTTPS)

Set `edge_cert_email` in the host inventory and provide `CLOUDFLARE_API_TOKEN` through the environment or local `.env`.

```bash
ansible-playbook -i inventory/hosts.yml playbooks/edge-prepare.yml
```

This installs root-managed Certbot configuration with the private Cloudflare DNS
credential, issues the `edge-sites` certificate via DNS-01 and installs a systemd
renewal timer. The `edge_cert_domains` role variable lists the certificate names.
The `uye_deploy` executor runs the signed NGINX image using
`/etc/uye-deploy/compose/edge.yml`. NGINX reads the same
`infra-edge_certbot_certs` volume, and the host inventory opens TCP ports 80 and 443, and 465 and 993
for mail programs in the home network and the VPN.

When adding an edge hostname, add it to `edge_cert_domains` and apply
`edge-prepare.yml` to update the certificate. If the site requires new
`APP_<SITE>_*` environment variables, add them to the executor's edge environment
and apply `uye-deploy.yml` before the new image reaches `infra-edge/main`.

`playbooks/telemetry.yml` installs the official NGINX exporter as an independent
container on `127.0.0.1:9113`. Alloy scrapes it every 30 seconds as `job="nginx"`
and pushes metrics to the production Prometheus.

Verify HTTPS routing from VPN and a non-VPN client after edge changes; the nginx
container healthcheck alone does not prove that every backend answers.

### Read-only Grafana API access for agents

When a named agent needs access, run `make agent-token NAME=<agent-name>` from
`infra-observability` on a trusted host that can reach Grafana. On `uye-home`, use
the default loopback URL and a temporary mode-`0600` `OBSERVABILITY_ENV_FILE`
containing `GRAFANA_ADMIN_PASSWORD`, sourced locally from
`/etc/uye-deploy/secrets/grafana-admin-password`. Remove the temporary file after
issuance. Send the command's stdout directly to the agent's secret store.

Give the agent the Grafana base URL and its own Bearer token. A remote agent needs
LAN or WireGuard connectivity to `https://grafana.uye.rocks`. The Viewer can query
the organization's Prometheus, Loki and Tempo data sources. Review the data exposed
by those sources before issuing a token. Tokens expire after 90 days by default
and can be revoked in Grafana under Administration → Service accounts.

## Setting up storage mounts

The `storage` role mounts block devices and persists the entries in `/etc/fstab` using `ansible.posix.mount`.

### Configure in `host_vars/<host>.yml`

```yaml
storage_mounts:
  - src: "UUID=xxxxxxxx-xxxx-xxxx-xxxx-xxxxxxxxxxxx"   # prefer UUID over /dev/sdX
    path: /data
    fstype: ext4
    opts: defaults
    state: mounted
```

Find the UUID of a block device on the server:

```bash
lsblk -o NAME,UUID,FSTYPE,SIZE,MOUNTPOINT
```

### Deploy

```bash
ansible-playbook -i inventory/hosts.yml playbooks/storage.yml
```

The mount directory is created if it doesn't exist. `state: mounted` both mounts immediately and adds the fstab entry. Use `state: present` to only write fstab without mounting.

---

## Setting up WireGuard VPN

Road-warrior setup: connect a MacBook or Android phone to the home network from anywhere. The server at `homeserver.uye.rocks` (`192.168.1.15`) acts as the VPN gateway. Clients get a tunnel IP in `10.0.0.0/24` and can reach the entire home LAN (`192.168.1.0/24`). The VPN resolver at `10.0.0.1` points `grafana.uye.rocks`, `filebrowser.uye.rocks` and `portainer.uye.rocks` to that tunnel address. The optional LAN resolver at `192.168.1.15` points the same names to the LAN address. Both forward other queries, including `vpn.uye.rocks`, to public DNS.

### Architecture

```
[MacBook / Android]  ──── WireGuard tunnel ────►  [uye-home : 10.0.0.1]
      10.0.0.2/3                                         │
                                                    iptables NAT
                                                         │
                                              [Home LAN 192.168.1.0/24]
```

- **Server** `10.0.0.1` — listens on UDP 51820, runs dnsmasq for VPN clients
- **MacBook** `10.0.0.2` — split tunnel: only `10.0.0.0/24` + `192.168.1.0/24` goes through VPN
- **Android** `10.0.0.3` — same split tunnel

### Prerequisites

On your **control machine** (MacBook), install WireGuard tools:

```bash
brew install wireguard-tools
```

### Step 1 — Forward the port on your router

WireGuard needs UDP 51820 to reach the server from the internet. Log in to your router admin panel and add a port forwarding rule:

| Setting | Value |
|---|---|
| Protocol | UDP |
| External port | 51820 |
| Internal IP | 192.168.1.15 |
| Internal port | 51820 |
| Remote Host / Source IP | _(leave blank)_ |

> **Important:** Leave any "Remote Host", "Source IP", or "Source Address" field **blank**. Filling it in restricts forwarding to a single IP, which will silently block connections from mobile networks (where the carrier IP changes constantly).

Save and apply. This only needs to be done once.

### Step 2 — Generate keypairs

Run the keygen playbook on your local machine. It generates server and client keypairs, saves them to `secrets/wireguard.yml` (gitignored), and writes ready-to-import client config files:

```bash
# Dry-run first — validates wg is installed, shows what would be created
ansible-playbook playbooks/keygen.yml --check

# Generate keys for real
ansible-playbook playbooks/keygen.yml
```

> **Note**: `--check` mode skips the key generation shell tasks (they have side effects) but validates that the `wg` binary is present. If it fails with "wg not found", install the tools first: `brew install wireguard-tools`.

Expected output:

```
TASK [Summary] *****
ok: [localhost] => {
    "msg": [
        "Keys written to secrets/wireguard.yml",
        "Client configs written to secrets/clients/",
        "",
        "Next steps:",
        "  1. Forward UDP 51820 on your router to 192.168.1.15",
        "  2. ansible-playbook -i inventory/hosts.yml playbooks/wireguard.yml",
        "  3. Import secrets/clients/macbook.conf into WireGuard app",
        "     For an existing Mac, back up the old profile and /etc/resolver/uye.rocks before testing.",
        "  4. For Android: qrencode -t ansiutf8 < secrets/clients/android.conf"
    ]
}
```

The `secrets/` directory is gitignored. **Back it up** — if you lose `secrets/wireguard.yml` you will need to regenerate all keys and re-import configs on every device.

> **Idempotent**: re-running `keygen.yml` will NOT overwrite existing keys if `secrets/wireguard.yml` already exists. To rotate all keys, delete `secrets/wireguard.yml` first.

### Step 3 — Deploy to the server

```bash
ansible-playbook -i inventory/hosts.yml playbooks/wireguard.yml
```

This will:

1. Load keys from `secrets/wireguard.yml`
2. Open UDP 51820 in UFW (WireGuard port)
3. Open port 53 (UDP+TCP) in UFW for VPN clients (`10.0.0.0/24`) — required for dnsmasq to be reachable through the tunnel
4. Set `DEFAULT_FORWARD_POLICY="ACCEPT"` in `/etc/default/ufw` so the kernel passes packets between interfaces
5. Install `wireguard` and `dnsmasq` packages
6. Enable IPv4/IPv6 forwarding via sysctl
7. Apply iptables FORWARD (accept from `wg0`) and MASQUERADE (NAT outbound on LAN interface) rules explicitly — these survive UFW resets independently of PostUp
8. Write `/etc/wireguard/wg0.conf` with your peers and NAT rules
9. Clear any previous service failure state, then enable and start `wg-quick@wg0`
10. Configure VPN DNS on `10.0.0.1:53` and, when `wireguard_lan_dns_enabled` is set, a separate LAN DNS listener and source-restricted UFW rule for `192.168.1.15:53`. To apply only DNS tasks, use `--tags dns`.

Verify on the server after the playbook finishes:

```bash
ssh uye-home
sudo wg show
```

You should see the interface up with two peer entries (macbook and android), zero traffic yet.

### Step 4 — Connect from MacBook

**a. Install WireGuard**

Install the GUI app from the [Mac App Store](https://apps.apple.com/app/wireguard/id1451685025). For CLI-only use, `wireguard-tools` is already installed if you followed the Prerequisites step.

**b. Import the config**

```bash
# GUI (App Store app) — double-click or:
open secrets/clients/macbook.conf

# CLI — copy config then bring up the interface
sudo cp secrets/clients/macbook.conf /etc/wireguard/macbook.conf
sudo wg-quick up macbook
```

**c. Activate the tunnel**

GUI: click the tunnel name in the WireGuard menu bar app → Activate.

For an existing Mac with `/etc/resolver/uye.rocks`, back up the resolver file and export the previous tunnel profile. After verifying the new profile with `DNS = 10.0.0.1`, move the old resolver file out of `/etc/resolver`. At home with WireGuard off, obtain the router's split DNS via DHCP, or use `192.168.1.15` as the DNS server for the home network when the router cannot serve local names. Check the system result with `dscacheutil -q host -a name grafana.uye.rocks` in both locations.

CLI:

```bash
sudo wg-quick up macbook
```

**d. Verify**

```bash
# Ping the VPN server
ping 10.0.0.1

# Reach a home LAN device
ping 192.168.1.1

# Confirm DNS resolves through the tunnel
dig +short grafana.uye.rocks @10.0.0.1
```

### Step 5 — Connect from Android

**a. Install WireGuard**

Install [WireGuard from Google Play](https://play.google.com/store/apps/details?id=com.wireguard.android).

**b. Generate a QR code on your Mac**

Install `qrencode` if not present:

```bash
brew install qrencode
```

Print the QR code in the terminal:

```bash
qrencode -t ansiutf8 < secrets/clients/android.conf
```

**c. Scan from the app**

In the WireGuard app on Android: tap **+** → **Scan from QR code** → point the camera at the terminal output.

**d. Activate and verify**

Toggle the tunnel on. Open a browser and navigate to `http://192.168.1.1` (your router admin panel) — if it loads, you're tunneled into the home network.

**e. SSH from Android (Termius)**

To SSH into the server over the VPN from Termius, you need an Android SSH key authorized on the server.

Generate a key in Termux:

```bash
ssh-keygen -t ed25519 -f ~/.ssh/id_android -C "android"
cat ~/.ssh/id_android.pub
```

Copy the public key output and add it to your `.env` file on the control machine:

```
ANDROID_SSH_PUBLIC_KEY=ssh-ed25519 AAAA...
```

Then re-run the users role to authorize the key on the server:

```bash
ansible-playbook -i inventory/hosts.yml playbooks/bootstrap.yml --tags users
```

In Termius: add a new host with address `10.0.0.1`, port `22`, username `rwrotson`, and import `~/.ssh/id_android` from the Termux keystore. Connect while the WireGuard tunnel is active.

### Adding a new peer

1. Generate a keypair for the new device on your Mac:

   ```bash
   wg genkey | tee /tmp/new_priv | wg pubkey > /tmp/new_pub && wg genpsk > /tmp/new_psk
   cat /tmp/new_priv /tmp/new_pub /tmp/new_psk
   ```

2. Add the keys to `secrets/wireguard.yml` under `wg_peers_keys`:

   ```yaml
   wg_peers_keys:
     macbook: { ... }
     android: { ... }
     ipad:                               # new device
       private_key: "<output of new_priv>"
       public_key:  "<output of new_pub>"
       psk:         "<output of new_psk>"
   ```

3. Add the peer to `inventory/host_vars/uye-home.yml`:

   ```yaml
   wireguard_peers:
     - name: macbook
       ...
     - name: android
       ...
     - name: ipad
       public_key:    "{{ wg_peers_keys.ipad.public_key }}"
       preshared_key: "{{ wg_peers_keys.ipad.psk }}"
       allowed_ips:   "10.0.0.4/32"
       persistent_keepalive: 25
   ```

4. Add the peer entry to `wg_peers` in `playbooks/keygen.yml`:

   ```yaml
   wg_peers:
     - { name: macbook, address: "10.0.0.2/32" }
     - { name: android, address: "10.0.0.3/32" }
     - { name: ipad,    address: "10.0.0.4/32" }   # add this
   ```

5. Regenerate client configs (keys already exist, only the config file is written):

   ```bash
   ansible-playbook playbooks/keygen.yml
   ```

6. Re-deploy the server config:

   ```bash
   ansible-playbook -i inventory/hosts.yml playbooks/wireguard.yml
   ```

   > **Note:** The wireguard role handler restarts `wg-quick@wg0` (not `wg syncconf`), so existing sessions for other peers will briefly drop and reconnect. This ensures PostUp iptables rules are always re-applied.

7. Import `secrets/clients/ipad.conf` on the new device.

### Adding a friend

A friend's device gets an address in `wireguard_guest_subnet` (`10.0.1.0/24`). It can open only
`https://10.0.0.1`, where `infra-edge` serves Plex to it, the public sites as to anyone, and 403 for
every other site. Other services, the home network, other peers and internet access through the
tunnel are closed on the server, whatever the device's own profile says.

Before the first friend, create the DNS record `A plex.uye.rocks → 10.0.0.1` in Cloudflare without the
proxy. Friends then keep their own DNS server. Some home routers drop public names with private
addresses (DNS rebind protection); such a friend needs another DNS server, for example `1.1.1.1`.

1. Append keys for the device to `secrets/wireguard.yml`; `wg_peers_keys` must be the last block there:

   ```bash
   n=anna-phone; k=$(wg genkey); printf '  %s:\n    private_key: "%s"\n    public_key: "%s"\n    psk: "%s"\n' "$n" "$k" "$(echo "$k" | wg pubkey)" "$(wg genpsk)" >> secrets/wireguard.yml
   ```

2. Add the peer to `wireguard_peers` in `inventory/host_vars/uye-home.yml`, with the next free address:

   ```yaml
     - name: anna-phone
       public_key: "{{ wg_peers_keys['anna-phone'].public_key }}"
       preshared_key: "{{ wg_peers_keys['anna-phone'].psk }}"
       allowed_ips: "10.0.1.2/32"
       persistent_keepalive: 25
   ```

3. Add it to `wg_peers` in `playbooks/keygen.yml`; the commented example there has the guest settings.
4. Run `ansible-playbook playbooks/keygen.yml`, then
   `ansible-playbook -i inventory/hosts.yml playbooks/wireguard.yml` (all tunnels reconnect).
5. Send `secrets/clients/anna-phone.conf` over a private channel, and invite the friend's Plex account
   to the libraries in Plex.

To remove a friend, delete the peer in steps 2 and 3, run `wireguard.yml`, and remove the account in Plex.

### Rotating keys

To replace all keys (e.g. a device was lost):

```bash
rm secrets/wireguard.yml secrets/clients/*.conf
ansible-playbook playbooks/keygen.yml
ansible-playbook -i inventory/hosts.yml playbooks/wireguard.yml
# Re-import client configs on all devices
```

### Troubleshooting

**Handshake never completes (no traffic after activating tunnel)**

- Confirm UDP 51820 is port-forwarded on your router to `192.168.1.15`.
- Check the firewall allows it: `sudo ufw status` — you should see `51820/udp ALLOW`.
- Check WireGuard is listening: `sudo ss -ulnp | grep 51820` on the server.
- On the client: `sudo wg show` — look for `latest handshake` under the peer; if it never appears, the UDP packets are not reaching the server.
- **Mobile networks only:** Check that the router port-forward rule has no "Remote Host" / "Source IP" restriction. A single IP in that field will silently block all connections from other addresses (e.g. mobile carrier IPs). Clear the field so any source IP is allowed.

**Connected but can't reach LAN (192.168.x.x unreachable)**

- Confirm NAT is active: `sudo iptables -t nat -L POSTROUTING -n -v` — should show a MASQUERADE rule for the LAN interface (`eth0` / `ens3`).
- Confirm `FORWARD` rule is present: `sudo iptables -L FORWARD -n` — should show `ACCEPT` for input from `wg0`.
- Confirm `AllowedIPs` in the client config includes `192.168.1.0/24`.
- If the MASQUERADE/FORWARD rules are missing (e.g. after a reboot with non-persistent iptables), re-run `wireguard.yml` — it applies these rules explicitly via `ansible.builtin.iptables` tasks.

**DNS not working through the tunnel (names don't resolve)**

- Confirm dnsmasq is running: `systemctl status dnsmasq` on the server.
- Test directly: `dig @10.0.0.1 google.com` from the client while the tunnel is up.
- Check dnsmasq is bound to the right address: `sudo ss -ulnp | grep 53` — should show `10.0.0.1:53`.
- Confirm UFW allows DNS from the VPN subnet: `sudo ufw status | grep 53` — should show port 53 allowed from `10.0.0.0/24`. If missing, re-run `wireguard.yml`.
- If `systemd-resolved` conflicts, check for port 53 conflicts: `sudo lsof -i UDP:53`.

**Can't SSH from Android / Termius (permission denied)**

The server only authorizes keys listed in `ssh_public_keys` in `group_vars/all.yml`. Android needs its own key:

1. Generate in Termux: `ssh-keygen -t ed25519 -f ~/.ssh/id_android -C "android"`
2. Add `ANDROID_SSH_PUBLIC_KEY=<contents of id_android.pub>` to `.env` on your control machine
3. Run: `ansible-playbook -i inventory/hosts.yml playbooks/bootstrap.yml --tags users`

Then import `~/.ssh/id_android` into Termius and connect to `10.0.0.1:22` (VPN must be active).

**"Connection refused" on 10.0.0.1:22 from Android (SSH / Termius)**

This is usually a transient tunnel state — the WireGuard session is mid-rekey or just reestablishing after a network change (e.g. switching from WiFi to mobile data). Android's kernel temporarily has no route to `10.0.0.1` and returns "Connection refused" rather than a timeout. Wait a few seconds and retry; it recovers on its own.

To confirm the tunnel is actually routing traffic, run on the server while attempting to connect from Android:

```bash
sudo tcpdump -i wg0 -n 'host 10.0.0.3' -c 20
```

If ICMP and TCP packets appear — the tunnel is fine and the connection failure was transient. If nothing appears — the tunnel is down; toggle WireGuard off and on in the Android app to force a new handshake.

Also check that `sudo wg show` shows a recent handshake for the android peer (within the last ~2 minutes).

**`nslookup` in Termux shows `8.8.8.8` even when VPN is active**

Termux has its own static `/etc/resolv.conf` that doesn't follow the Android system DNS set by WireGuard. This means `nslookup` in Termux uses `8.8.8.8` regardless of the VPN state, while `ssh` and other tools use the system resolver (`10.0.0.1` when the tunnel is active). This discrepancy is normal — use `nslookup <host> 10.0.0.1` to explicitly test VPN DNS.

**`keygen.yml` fails with "wg not found"**

```bash
brew install wireguard-tools
```

**Re-running `wireguard.yml` shows no changes but dnsmasq isn't forwarding**

Check upstream DNS reachability from the server: `dig @8.8.8.8 vpn.uye.rocks`. The VPN and LAN upstreams are set by `wireguard_upstream_dns` and `wireguard_lan_dns_upstream`.

**`wireguard.yml` fails with "Could not find the requested service wg-quick@wg0"**

This happens when the `wireguard-tools` package was just installed and systemd hasn't been reloaded yet, or when a previous failed run left the service in an unrecoverable state. The role handles this automatically via `systemctl reset-failed` and `daemon_reload: true`, so re-running the playbook is usually enough. If it persists, reset manually:

```bash
ssh uye-home
sudo systemctl reset-failed wg-quick@wg0
sudo systemctl daemon-reload
```

Then re-run the playbook.
