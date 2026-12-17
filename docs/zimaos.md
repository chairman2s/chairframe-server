# Hosting on the ZimaCube (ZimaOS)

The server will run as a Docker app on a **ZimaCube running ZimaOS**. ZimaOS is IceWhale's NAS OS, built on
CasaOS, with Docker apps described by a compose file plus an `x-casaos` metadata block.

Sources were read on 2026-12-04 and are listed at the end. Anything marked **(unverified)** was not in the
pages read. Check it on the ZimaCube itself.

## What the ZimaOS developer docs say

### App = a docker-compose file with a top-level `x-casaos` block

- **Layout:** each app is `Apps/<folder>/docker-compose.yml`. The app's identity comes from the top-level
  `name` and `x-casaos.id`, not from the folder name.
- **Validity:** it must be valid YAML and pass `docker compose config -q`.
- **Legacy blocks:** `x-casaos` blocks inside a service are legacy and are dropped by the v2 store build.
  Use only the top-level one.

**Fields kept in the compose file at runtime:**

| Field | Required | Notes |
|---|---|---|
| `id` | yes | Reverse-domain ID, e.g. `com.chairman2s.chairframe-server`. Letters, digits, `.`, `_`, `-`. At least two segments. Lowercased at build |
| `main` | yes | The `services:` entry that serves the web UI |
| `index` | yes in practice | Path appended to the entry URL, usually `/` |
| `port_map` | yes | Web UI port as a **quoted string** (`"8090"`). An unquoted number is a listed mistake |
| `scheme` | no | `http` or `https` |
| `icon` | yes | A reachable URL |
| `title` | yes | Locale-keyed, must include `en_US` |

**Metadata fields:**

| Field | Notes |
|---|---|
| `tagline`, `description` | Locale-keyed |
| `category` | One of `Media`, `Productivity`, `Home`, `Networking`, `AI`, `Finance`, `Social`, `Developer`, `Others`. **Media** fits this app |
| `architectures` | Array, e.g. `[amd64]` |
| `version` | semver string, used for upgrades |
| `author`, `developer` | |
| `tips.before_install.en_US` | Shown before install |
| `thumbnail`, `screenshot_link` | |
| `update_at`, `release_notes` | |
| `website`, `repo`, `support`, `docs` | |

### Ports

- **`WEBUI_PORT`:** a magic variable. ZimaOS/CasaOS picks a free port once and keeps it. Use it as
  `published: ${WEBUI_PORT:-8090}` and `port_map: ${WEBUI_PORT:-8090}`. Supported since CasaOS 0.4.4.
- **Use a fixed port instead.** The EO1 stores the server address in `eo1.txt` (`server=http://<ip>:8090/frame`)
  and only reads it at boot, so the port must never change.

### Other details from the docs

- **Host services:** to reach a service on the ZimaCube host from inside the container, add
  `extra_hosts: ["host.docker.internal:host-gateway"]`. `localhost` won't work.
- **Environment variables:** variables set by the user are stored in `/etc/casaos/env`. Changes only apply
  once the container is recreated.
- **Escaping:** write `$$` for a literal `$` in config files.
- **GPU:** Nvidia needs `runtime: nvidia`, `ipc: host` and `NVIDIA_VISIBLE_DEVICES: all`. This app doesn't
  need a GPU: ffmpeg runs fine on the CPU, with 1–2 jobs at a time.

### SSH to the ZimaCube

- **Turn it on:** Settings → **Developer Mode** → toggle **SSH Access** "On". The docs describe this for
  ZimaOS v1.2.5 and later.
- **Logins:** ZimaOS user accounts can log in. "The root password must be created by connecting a monitor."
- **Web terminal:** there's a built-in web terminal (ttyd), turned on with a single toggle.

### Your own app store (optional, later)

Not planned: Custom Install is enough for one app. A third-party store is a GitHub repo with three parts:
- `Apps/<App>/docker-compose.yml` plus its assets.
- `store-config.json`, with `store_id`, `name` and `maintainer`.
- `supported-languages.json`.

It's built with `./scripts/build_dist.sh` or the `IceWhaleTech/build-appstore-action`, and the `dist/` is
published on any HTTPS static host, such as GitHub Pages. This is overkill for one app. Installing it as a
custom app is enough.

## Checked on the ZimaCube (2026-12-04)

Over SSH as `chairman` (key login; see "SSH notes" below).

| | |
|---|---|
| System | ZimaOS **v1.8.0**, **x86_64**, Intel i5-1235U (12 threads), Docker 27.5.1 |
| Intel GPU | `/dev/dri/renderD128` exists, so Quick Sync is possible later. v1 transcodes on the CPU |
| `docker compose` | **not available** to the SSH user. Deploying with `docker compose up` over SSH is out: install through Custom Install with `image:` |
| CasaOS apps | compose files live in `/DATA/.casaos/apps/<app>/` |
| App data | `/DATA/AppData/<app>/` exists and is used by the other apps. Use `/DATA/AppData/eo1bian-server` |
| Photos | `/DATA/Gallery` is **empty**. The family archive is `/DATA/Media/media/Gallery` (year folders, PhotoPrism's originals). The server's **library** is a new, dedicated folder: `/DATA/Media/media/EO1/<Album>/` |
| Port 8090 | free |
| Address | `192.168.1.13`. `zimacube.local` also resolves to an IPv6 link-local address. Set a DHCP reservation in UniFi |
| Exposure | nginx-proxy-manager (80/443) and DuckDNS run on the ZimaCube. The only proxy host points at the WireGuard UI on another machine. **Never add one for 8090** |

Still to check when installing: the exact Custom Install steps in the ZimaOS UI.

### SSH notes

- `chairman`'s home folder is `/DATA`, owned by root, so `ssh-copy-id` fails. Create `/DATA/.ssh` with `sudo`
  (owned by `chairman`, mode 700) and add the key to `authorized_keys` by hand.
- sshd resets connections ("kex_exchange_identification: Connection reset by peer") for a while after a few
  failed logins from the same machine, which includes key logins that are refused. Wait a minute and retry.
- Docker commands work over SSH (the user is in the `docker` group) but warn that `/DATA/.docker/config.json`
  can't be read. That is harmless.

## Draft compose for the ZimaCube

```yaml
name: chairframe-server
services:
  chairframe-server:
    image: ghcr.io/chairman2s/chairframe-server:latest   # public image, built by GitHub Actions
    container_name: chairframe-server
    ports:
      - target: 8090
        published: "8090"          # fixed: the EO1's eo1.txt points at this port
        protocol: tcp
    volumes:
      - type: bind
        source: /DATA/Media/media/EO1                # the library: one folder = one album
        target: /photos
        read_only: true
      - type: bind
        source: /DATA/AppData/eo1bian-server         # cache of converted files + playlist state
        target: /data
    environment:
      TZ: Europe/Oslo
      MAX_JOBS: "1"
    restart: unless-stopped
x-casaos:
  id: com.chairman2s.chairframe-server
  main: chairframe-server
  index: /
  port_map: "8090"
  scheme: http
  icon: https://raw.githubusercontent.com/eo1bian/eo1bian/main/remote/icon.svg   # placeholder: use your own icon
  title:
    en_US: EO1 server
  tagline:
    en_US: Streams portrait photos and videos to an Electric Objects EO1 running eo1bian
  category: Media
  architectures: [amd64]
  version: "0.1.0"
  tips:
    before_install:
      en_US: Put album folders in /DATA/Media/media/EO1. Set server=http://192.168.1.13:8090/frame in the EO1's eo1.txt and reboot the frame.
```

The icon URL is a placeholder: check that it exists, or put a real icon in this repo. The app's own web UI
(albums, rejected files, status) is what ZimaOS opens from `index: /`.

## Network

- **Fixed address:** give the ZimaCube a fixed IP, or a DHCP reservation in UniFi. The EO1 needs a stable
  address and may not resolve `.local` names.
- **Frame and ZimaCube on the same LAN:** the frame's Wi-Fi has roamed between UniFi access points and dropped off
  several times, and it has had DNS lookup failures. Use an IP, not a hostname, in `server=`.
- **No authentication:** the frame sends no credentials, so the API is open. Don't expose port 8090
  through a ZimaOS remote access feature, a reverse proxy or a tunnel.

## Sources

Read:
- https://www.zimaspace.com/docs/developer/
- https://www.zimaspace.com/docs/developer/app-store-compose-x-casaos
- https://www.zimaspace.com/docs/developer/docker-app-publishing
- https://www.zimaspace.com/docs/developer/app-store-create-from-scratch
- https://www.zimaspace.com/docs/developer/app-store-faq
- https://www.zimaspace.com/docs/developer/openapi-developer-guide
- https://www.zimaspace.com/docs/zimaos/app-store/
- https://www.zimaspace.com/docs/developer/how-to-open-ssh-in-zimaos
- https://www.zimaspace.com/docs/developer/ssh-setup

Linked from those pages but not read. These may fill the gaps above:
- https://www.zimaspace.com/docs/zimaos/app-store/awesome-third-party-stores
- https://www.zimaspace.com/docs/zimaos/app-store/cli-guide
- https://www.zimaspace.com/docs/developer/app-store-repository-structure
- https://www.zimaspace.com/docs/developer/app-store-ci-cd
- https://github.com/IceWhaleTech/IceWhale-OpenAPI
