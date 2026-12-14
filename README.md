# nextrans

Hand over files for a while. Put them in a drawer, share the drawer with accounts on the same server or pass on a
link, and when the drawer expires, everything in it is gone by itself. Self-hosted, for a family or a small group.

![A drawer with its files: the flat's contract, meter readings and floor plans, two files marked new from the person it is shared with](docs/screenshots/drawer.png)

*A drawer shared with another account: what they put in is marked "New", and every file says who added it and
whether somebody picked it up.*

![Holiday photos as tiles in the dark look, with the time left until the drawer expires](docs/screenshots/tiles.png)

*Pictures as tiles, here in the dark look. Each drawer says how long it has left.*

<p>
  <img src="docs/screenshots/phone.png" alt="A drawer on a phone: its files, the days left and a large button to add photos, files or pictures from the camera" width="30%">
</p>

*On a phone nextrans installs from the browser as an app; for iPhone and iPad there is also the app in the App Store.*

## What is there

- **Drawers that expire.** A drawer holds files and folders for a day, a week, a month or until a day you pick, up to
  the longest time the operator allows (90 days unless set otherwise). A day before the end comes a reminder; extend
  it, or let it go, and everything in it is deleted by itself. A drawer can also stay: then each file goes a set number of days after it
  arrived.
- **Put things in, take them out.** Drag files and whole folders in, up to 20 GB each by default. Uploads resume
  after a lost connection, also hours later. Download a file, a selection or the whole drawer as one ZIP.
- **Preview** of pictures (also HEIC from iPhones), videos, music, PDFs and texts, without downloading.
- **Share with accounts** on the same server, to read or to change. What somebody else put in is marked "New"; mails
  about it come bundled, not one per file.
- **A link for guests,** with a password and a limit on how often it can be picked up if you like. You see when
  somebody picked something up.
- **A mailbox** for people without an account: they drop files into your drawer through a link and never see what
  is in it.
- **Limits** for the longest time, the largest file and the room each account has, and an address of its own for
  guests, so that the rest of nextrans can stay inside your network.
- **On iPhone and iPad** with [nextrans in the App Store](https://apps.apple.com/app/nextrans/id6845507000): pair it
  with a QR code, put files in from the share menu or the Files app, and get notices when something arrives, is
  picked up or is about to expire.
- **For programs:** API keys that read, only upload or change, each for its own account.
- **Accounts and operation** as in every nex app: invitations, sign-in with a password, passkeys or an OpenID Connect
  provider such as authentik, a second factor, mail, backups, a log, update checks, German and English, light and
  dark, installable as a web app.

## Start

```yaml
services:
  nextrans:
    image: ghcr.io/derkezorm/nextrans:latest
    container_name: nextrans
    restart: unless-stopped
    ports:
      - "8710:8000"
    volumes:
      - ./data:/data
    environment:
      PUID: 1000
      PGID: 1000
      TZ: Europe/Berlin
```

The [docker-compose.yml](docker-compose.yml) in this repository has the same service with every option explained.

Open `http://<your-host>:8710` and create the first account: it becomes the operator and needs the setup code from the
log (`docker logs nextrans`), or the one set in `NEXTRANS_SETUP_TOKEN` (16 characters at least). Further accounts come
by invitation. nextrans runs at the root of its address, never under a subpath.

Locked out as the operator? A link to set a new password comes from inside the container:

```
docker exec -u nextrans nextrans python -m app.emergency reset-link <username or email>
```

## Backups

A backup holds accounts, drawers, shares, links for guests and all settings, never the files in the drawers:
handovers are for a while, so the backup stays small. Restored on a server without the files, the drawers come back
and an entry whose file is missing says so.

## Settings

| Variable | Meaning |
|---|---|
| `NEXTRANS_DATA_DIR` | Database, files of the drawers, backups, logs, added languages. In the container `/data`. A local disk, never a network share. |
| `NEXTRANS_SETUP_TOKEN` | The code the first account needs, at least 16 characters. Without it nextrans makes one at every start until it is set up and writes it to the log. |
| `NEXTRANS_SECOND_FACTOR_OFF` | Emergency only: `true` asks nobody for a second factor until it is removed. The log warns while it is set. |
| `NEXTRANS_PUBLIC_URL` | The address people reach nextrans under (invitation links, the providers' redirect). Can also be set in the interface, which wins. |
| `NEXTRANS_TRUSTED_PROXIES` | Addresses or networks of reverse proxies whose `X-Forwarded-For` and `X-Forwarded-Proto` count. |
| `NEXTRANS_OPERATOR_NETWORKS` | Networks the operator's settings may be changed from. Empty: from anywhere. |
| `NEXTRANS_SECRET_KEY` | The key for the server's own secrets. Empty: a random one in the data folder. |
| `NEXTRANS_SESSION_DAYS` | How long a sign-in in the browser lasts, in days (30). |
| `NEXTRANS_COOKIE_SECURE` | `auto`, `true` or `false`: whether the sign-in cookie needs https. |
| `NEXTRANS_LOG_LEVEL` | Overrides the log level set in the interface: `quiet`, `normal`, `detailed`, `trace`. |
| `NEXTRANS_COOKIE_SUFFIX` | Keeps the sign-ins of two instances on one host apart. |
| `NEXTRANS_PUSH_RELAY` | The relay that hands notices to Apple for the iPhone and iPad app (`https://push.nexapps.dev`). It sees only what is encrypted for the device. Empty: nothing goes out. |
| `NEXTRANS_API_DOCS` | `true` serves `/api/docs` and `/api/openapi.json`. |
| `TZ` | The server's time zone; backups run in it. |
| `PUID`, `PGID` | Who owns the files in the data folder. |

A variable with a wrong value stops the start with a line in the log that names it and the values it takes. So does a
data folder that is missing or that nextrans cannot write to.

## Development

```sh
cd backend && python -m venv .venv && .venv/bin/pip install -r requirements-dev.txt
NEXTRANS_DATA_DIR=../data-dev .venv/bin/uvicorn app.main:app --port 8712
cd frontend && npm ci && npm run dev    # http://127.0.0.1:5710
```

Checks: `pytest -q -n 4` and `ruff check .` in `backend`, `npx vitest run`, `npm run lint` and `npm run build` in
`frontend`.

## Licence

AGPL-3.0, see `LICENSE`. What nextrans ships or depends on, with its licence, is listed in
[THIRD-PARTY.md](THIRD-PARTY.md).
