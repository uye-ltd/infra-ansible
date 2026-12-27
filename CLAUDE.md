# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Commands

```bash
# Install required collections (once)
ansible-galaxy collection install -r requirements.yml

# Run a playbook
ansible-playbook -i inventory/hosts.yml playbooks/<name>.yml

# Dry-run (check mode — no changes applied)
ansible-playbook -i inventory/hosts.yml playbooks/<name>.yml --check --diff

# Run only specific tags
ansible-playbook -i inventory/hosts.yml playbooks/<name>.yml --tags <tag>

# Lint everything
ansible-lint

# Lint a single file
ansible-lint playbooks/<name>.yml
```

## Playbooks

| Playbook | Roles applied | Notes |
|---|---|---|
| `bootstrap.yml` | common, users, ufw | |
| `docker.yml` | docker | |
| `git.yml` | git | |
| `edge-prepare.yml` | edge | Clone/configure edge and issue DNS-01 certificate |
| `storage.yml` | storage | |
| `keygen.yml` | _(localhost only)_ | Run once before `wireguard.yml` — generates keypairs, writes `secrets/wireguard.yml` and `secrets/clients/*.conf` |
| `wireguard.yml` | ufw, wireguard | Requires `secrets/wireguard.yml` (produced by `keygen.yml`) |
| `uye-deploy.yml` | uye_deploy | Install/update the signed release executor; timer and release-group state come from `host_vars` (`uye_deploy_timer_enabled`, `uye_deploy_{postgres,uye_mail,uye_mail_server,keycloak,observability,telemetry,mongodb,rabbitmq,uyepress,uyeradio,uyecast,uyecat,tg_alerter,proxy_service,trawl,uye_gate,filebrowser}_enabled`) |
| `postgres.yml` | uye_deploy | First Postgres install: secrets, signed release, tenant provision, initial backup. Also installs the optional offsite copies of the backups, with their key from the Keychain |
| `keycloak.yml` | uye_deploy | Checks the published images, networks, secrets, tenant provision, signed infra-keycloak release; executor hook `uye-keycloak-sync` applies the realms, with the optional Turnstile and Google keys from `host_vars` and the Keychain; then prompts for the first administrator (never pass it with `-e`). Run after `postgres.yml` with the keycloak tenant merged |
| `keycloak-invite.yml` | _(none)_ | Prompts for an email and runs `uye-keycloak-sync invite`: user in the realm `uye`, access to Lexikon, invitation mail. Needs a terminal; never pass the address with `-e` |
| `uye-mail.yml` | uye_deploy | Checks the published image, networks, volume, Brevo credentials from the control machine's Keychain (item `uye-mail-brevo-smtp`), signed uye-mail release. Run before merging an infra-keycloak release that needs mail |
| `uye-mail-server.yml` | uye_deploy | Inbound mail. Checks the published image, network, volumes, hash of the mailbox password (Keychain item `uye-mail-admin-password`), nightly backup to `/data/.mail-backups`, signed release. Run after `uye-mail.yml`; names and firewall separately: `wireguard.yml --tags dns`, `bootstrap.yml --tags ufw` |
| `observability.yml` | uye_deploy | Declared volumes/networks (`uye_deploy_volumes`/`_networks`), Grafana secrets, signed infra-observability release (Alertmanager, Prometheus, Loki, Tempo, Grafana). A new image in a group needs the catalog installed before the release that publishes it: see README, "Upgrade: Alertmanager" |
| `telemetry.yml` | uye_deploy | Volumes/network, GID-rendered manifests, signed infra-telemetry release (after observability) |
| `mongodb.yml` | uye_deploy | Secrets, user snapshots, mongo-backup release, mongod start (`-e mongodb_upgrade=true` to upgrade), keyfile, `rs.initiate`, user sync |
| `rabbitmq.yml` | uye_deploy | Secrets, user snapshots, signed infra-rabbitmq release; executor hook syncs admin and users |
| `uyepress.yml` | uye_deploy | Volume/networks, `/etc/uye-deploy/secrets/uyepress.env` (tenant DSNs, session secret once, `-e uyepress_admin_password_hash=...`, `-e @file` with `uyepress_app_env`), with `uye_deploy_uyepress_keycloak_login` also Keycloak's settings and networks, tenant provision, signed uyepress release. Run after `postgres.yml` with the uyepress tenant merged |
| `uyeradio.yml` | uye_deploy | Checks and pulls the four published images, volumes/networks, one env file per container under `/etc/uye-deploy/secrets/uyeradio*.env` (tenant DSNs, stream and Icecast secrets once), the channel list from `origin/main` of `../uyeradio`, playlist rules and music mounts from `host_vars`, client secret for Keycloak and uye-gate, the broker URL, signed infra-rabbitmq and uyeradio releases, `/ready`. Run after `postgres.yml` with the uyeradio tenant and `rabbitmq.yml` with its user merged, and again after a change of the channel list, the rules or the music |
| `uyeradio-avatars.yml` | _(none)_ | Imports the avatar library of the radio from `-e uyeradio_avatars=<local directory>` into the volume `uyeradio_data`. Once, after `uyeradio.yml` |
| `uyecat.yml` | uye_deploy | Checks and pulls the two published images, networks, `/etc/uye-deploy/secrets/uyecat*.env` (tenant DSNs; the owner's only for the server; Spotify app and Discogs token from `-e @file` with `uyecat_app_env`, needed on the first run), the messages secret for tg-alerter, client secret for Keycloak and uye-gate, tenant provision, signed infra-keycloak and uyecat releases, `/ready`. The worker is the server image. See README, "uyecat", for the order |
| `uyecast.yml` | uye_deploy | Checks and pulls the two published images, networks, `/etc/uye-deploy/secrets/uyecast.env` (tenant DSNs, broker password, the catalogue only with `uye_deploy_uyecast_catalog_enabled`), client secret for Keycloak and uye-gate, tenant provision, signed infra-rabbitmq, infra-keycloak and uyecast releases, `/ready`. See README, "uyecast and tg-alerter", for the order |
| `tg-alerter.yml` | uye_deploy | Checks the published image, networks, `/etc/uye-deploy/secrets/tg-alerter.env` (Grafana's webhook secret; bot token, chat id and optional heartbeat URL from `-e @file` with `tg_alerter_app_env`, token and chat id needed on the first run), volume for its state, Grafana's secret and network, signed tg-alerter release, `/ready` |
| `proxy-service.yml` | uye_deploy | Networks, `/etc/uye-deploy/secrets/proxy-service.env` (tenant DSNs, encryption key once), tenant provision, signed proxy-service release. Run after `postgres.yml` with the proxy-service tenant merged |
| `uye-gate.yml` | uye_deploy | Checks the published image, networks, `/etc/uye-deploy/secrets/uye-gate.env` (tenant DSNs, `LEXIKON_CLIENT_SECRET` and the optional `UYEPRESS_CLIENT_SECRET` and `UYERADIO_CLIENT_SECRET` from `keycloak-config.env`, encryption key once), tenant provision, signed uye-gate release, `/ready`. Run after `postgres.yml` with the uye-gate tenant merged and after `keycloak.yml` |
| `trawl.yml` | uye_deploy | Checks the published image, networks, signed infra-trawl release; connects the uyepress server to TRAWL (recreates it once). Give the service `infra-trawl-trawl` a group in proxy-service first |
| `filebrowser.yml` | uye_deploy | Checks the published image, network, database (new server: creates it with `FILEBROWSER_ADMIN_PASSWORD`), signed filebrowser-setup release |
| `navidrome.yml` | uye_deploy | Network, `/etc/uye-deploy/secrets/navidrome.env` (key copied once from the old checkout), backup directory on `/data`, signed navidrome-hub release. The first run backs up the database and replaces the hand-started containers |
| `plex.yml` | uye_deploy | Volume/networks, signed plex-hub release, then on the server: asks for a plex.tv/claim token (never pass it with `-e`), creates missing libraries, writes `/etc/uye-deploy/secrets/plex/token` for the exporter |
| `site.yml` | common → users → ufw → git → docker → wireguard → storage | Requires `secrets/wireguard.yml` |

## Repository layout

```
playbooks/          # Thin orchestration entrypoints — import roles, set play vars
  templates/        # Templates used by local (localhost) playbooks (e.g. WireGuard client configs)
roles/
  common/           # Package updates, base tools, timezone, hostname
  users/            # User accounts, SSH keys (`ssh_public_keys` list), sudo grants
  ufw/              # Firewall: default deny-in, allow-out, configurable rule list
  docker/           # Docker CE install (Debian + RedHat), docker group membership
  git/              # Clone/pull repos (public HTTPS + private SSH via GitHub App token)
  edge/             # Certbot DNS credential, certificate and renewal timer
  wireguard/        # WireGuard server: install, sysctl, wg0.conf, UFW rules (51820/udp + 53 from VPN subnet), explicit iptables FORWARD/MASQUERADE, wg-quick service, dnsmasq
  storage/          # Mount block devices via ansible.posix.mount, persist in /etc/fstab
  uye_deploy/       # Signed release executor: /usr/local/libexec/uye-deploy, targets.json allowlist (vars/main.yml catalog), fixed Compose manifests (files/compose, templates/compose), systemd timer, Postgres provision, MongoDB/RabbitMQ user sync and Keycloak realm sync helpers, per-service tasks
inventory/
  hosts.yml         # Static YAML inventory
  group_vars/       # Variables scoped to host groups
  host_vars/        # Variables scoped to individual hosts
secrets/            # Gitignored — generated by keygen.yml, never committed
  wireguard.yml     # Server private key + all peer keys (loaded by wireguard role via include_vars)
  clients/          # Per-device WireGuard .conf files, importable or scannable as QR
requirements.yml    # ansible.posix + community.general collections
```

Each role follows the standard layout: `tasks/`, `handlers/`, `defaults/`, `vars/`, `meta/`, and `templates/` where needed.

## Architecture

**Playbooks vs roles:** Playbooks in `playbooks/` are thin orchestration files that import roles and set play-level vars. All reusable logic lives in roles.

**Multi-OS support:** Tasks that install packages must branch on `ansible_os_family` (Debian vs RedHat) or use `ansible_pkg_mgr`. Use `include_tasks` with `when:` rather than inline conditionals on every package task.

**Secrets:** Several patterns are used depending on the role:

- **WireGuard** — keys live in `secrets/wireguard.yml`, generated once by `playbooks/keygen.yml` and loaded into the role via `ansible.builtin.include_vars`. Never commit this file. Back it up externally.
- **Executor services** — Postgres, Keycloak, Grafana, MongoDB, RabbitMQ, uyepress session, uyeradio, uyecast and uyecat client secrets and uyecat's messages secret are generated on the server by `uye_deploy` (`openssl rand -hex 32`, once, never overwritten) into root-owned files under `/etc/uye-deploy/secrets/`. They never leave the server and are never shell-sourced. Images receive them only through the executor's process env (`secrets` in `targets.json` → Compose `secrets: environment:`), `env_file`, stdin of `docker exec -i` (user sync helpers), or `docker run --env NAME` with the value only in the client's process environment (`uye-keycloak-sync`). uyepress operator inputs (admin argon2id hash, app tokens) come from extra vars and are written into `uyepress.env` only when given. The tg-alerter bot token, chat id and heartbeat URL (`tg_alerter_app_env`) work the same way, into `tg-alerter.env`, and the Spotify app, Discogs token and Bandcamp cookies of uyecat (`uyecat_app_env`) into `uyecat.env`.
- **Keycloak: Turnstile and Google** — optional. The public values are `uye_deploy_keycloak_turnstile_site_key` and `uye_deploy_keycloak_google_client_id` in `host_vars`; the secrets are the login Keychain items `uye-keycloak-turnstile-secret` and `uye-keycloak-google-client-secret` of the control machine. `playbooks/keycloak.yml` reads them with `security`, under `no_log`, into `/etc/uye-deploy/secrets/keycloak-config.env`. Never print them or pass them with `-e`.
- **Postgres offsite copies** — optional. The settings `uye_deploy_postgres_offsite_*` are in `host_vars`; the write-only storage key is the login Keychain items `uye-postgres-offsite-access-key` and `uye-postgres-offsite-secret-key` of the control machine. `playbooks/postgres.yml` reads them with `security`, under `no_log`, into `/etc/uye-deploy/secrets/postgres-offsite/`, which is mounted into postgres-backup. The private `age` key must never reach the server or this repository.
- **uye-mail** — the Brevo SMTP login and key live in the login Keychain of the control machine. `playbooks/uye-mail.yml` reads them with `security`, under `no_log`, into `/etc/uye-deploy/secrets/uye-mail/sasl_passwd`, which is mounted into the relay. Never print them or pass them with `-e`.
- **uye-mail-server** — the mailbox password is the login Keychain item `uye-mail-admin-password` of the control machine. `playbooks/uye-mail-server.yml` hashes it there in one shell, with the installed salt, and only the SHA512-CRYPT hash reaches Ansible and `/etc/uye-deploy/secrets/uye-mail-server/password`. The file `aliases` beside it is written by hand: the addresses are private and must not enter this repository.
- **Everything else** — secrets are pulled at runtime from the local `.env` file (via `lookup('env', ...)` with a `regex_findall` fallback that reads `.env` directly) or from an external secrets manager. The `.env` file sits in the repo root and is gitignored. Current secrets used this way:
  - `FILEBROWSER_ADMIN_PASSWORD` — filebrowser admin password, used only when `filebrowser.yml` creates a new database
  - `ANDROID_SSH_PUBLIC_KEY` — ed25519 public key for Android SSH access (Termius); added to `ssh_public_keys` list for the user in `group_vars/all.yml`
  - `CLOUDFLARE_API_TOKEN` — Cloudflare API token (Zone:DNS:Edit + Zone:Read for `uye.rocks`); used by Certbot for DNS-01. The edge role writes the credential to `/etc/infra-edge/cloudflare.ini`.

## Conventions

- **Release groups:** run `uye_deploy` playbooks from an up-to-date `main`. `tasks/guard.yml` stops a run that would drop an installed group from `targets.json` or the Keycloak login of uyepress (`uyepress-keycloak-login`); to remove one on purpose, add `-e uye_deploy_remove_groups=<group>`.
- **Changed manifests:** the executor recreates a service only for a new image. Include `tasks/recreate.yml` for a service whose manifest or environment must take effect at once; it keeps the signed digest.
- **Tags:** Every role is tagged with its own name (e.g. `tags: docker`); within a role, group related tasks under sub-tags (e.g. `tags: docker,install`). This allows targeted runs.
- **Handlers:** Service restarts and reloads go in `handlers/main.yml` and are triggered with `notify:`. Never call the `service` module directly in tasks for restarts. Note: the `wireguard` role handler uses `state: restarted` (not `wg syncconf`) so that PostUp iptables rules are re-applied on every config change.
- **Defaults vs vars:** Put all tuneable knobs in `defaults/main.yml` (lowest precedence, safe to override). Put role-internal constants that should never be overridden in `vars/main.yml`.
- **Idempotency:** Every task must be safe to re-run. Avoid `command`/`shell` unless `creates:`, `removes:`, or `changed_when:` is set.
- **Collections:** Use FQCN for all modules (e.g. `ansible.builtin.apt`, `community.general.ufw`). Required collections are declared in `requirements.yml`.
- **check_mode:** Tasks that must run even during `--check` (e.g. read-only probes like `which wg`) should set `check_mode: false`. Tasks with side effects (key generation) are intentionally skipped in check mode.
- **Firewall ownership:** The `ufw` role owns the rules in `ufw_rules`, including SSH and the HTTP, HTTPS, IMAP and submission ports of infra-edge on `uye-home`. Ports that Docker publishes on all addresses bypass ufw; only port 25 of `uye-mail-server` does that. Each service role opens its own ports directly via `community.general.ufw`. The `ufw` role does **not** reset the firewall — re-running `bootstrap.yml` will not close ports opened by WireGuard. To add ports that the `ufw` role manages, extend `ufw_rules` in `host_vars/<host>.yml`.
- **User group membership:** Always use `append: true` on `ansible.builtin.user` tasks that set `groups:`. Without it the module replaces the user's full group list, silently removing memberships added by other roles (e.g. the `docker` group added by the docker role).
