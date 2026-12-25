# The interface for the iPhone and iPad app

nextrans-ios talks to nextrans over two surfaces:

- **`/api/app/1`**: the shared device module (geraete): `hello`, pairing, the device itself, notifications, and `me`.
- **`/api`**: nextrans's own member routes, the same ones the web page uses. The device calls them with its key.

Everything is JSON over HTTPS unless noted. Times are ISO 8601 in UTC, and sizes are in bytes.

## Signing in

1. **Find the server.** `GET /api/app/1/hello` needs no key.

   ```json
   {"app": "nextrans", "api": 1, "min_api": 1, "version": "0.2.1", "sign_in": ["password", "oidc"],
    "features": ["drawers", "uploads", "idempotency", "sharing", "guest_links", "mailbox", "previews", "live",
                 "recent", "changes", "guest_link_ensure", "device_locale", "preview_ticket", "push",
                 "widget_push"],
    "pairing": ["qr", "code", "browser", "icloud"]}
   ```

   `push` and `widget_push` appear only while a relay is set.
2. **Pair the device.** There are two ways (from the module):
   - **QR code.** The person opens *Mein Konto › Verbindungen › iPhone oder iPad verbinden* in the browser. The app
     scans the code and sends `POST /api/app/1/pairing/{id}/key` with
     `{"secret": "…", "device_name": "Kims iPhone", "device_kind": "ios"}`.
   - **Sign-in sheet.** The app opens `{server}/app-connect?state=…&challenge=…` in the system's sign-in sheet. It gets
     back `nextrans://…?code=…` and exchanges that with `POST /api/app/1/pairing/code`.

   The answer is `{"token": "trd_…", "device": {...}}`. The person's address gets a mail saying "new sign-in".
3. **Send the key and the app line on every request.** Every request carries
   `Authorization: Bearer trd_…` and `X-Nex-App: nextrans-ios/1.0.0 (iPhone 16; iOS 26.1)`.
4. **Ask who you are.** `GET /api/app/1/me` returns the account, this device, `server_id`, `offers`, `version`,
   `features` and `locale` (the language and time zone this device named for its notifications, see below).
5. **Disconnect.** `DELETE /api/app/1/device` disconnects this device. `/api/app/1/devices` lists the account's other
   devices.

### Refusals of the key

All of these come in the module's form: `{"detail": {"code": "…", "message": "…"}}`.

| Status | Code | Meaning |
|---|---|---|
| 401 | `device_disconnected` | The device was disconnected, or the key is unknown. Pair again. |
| 401 | `account_blocked` | The account is blocked or deleted. The device rests and works again once the account is back. |
| 401 | `second_factor_required` | The operator requires a second factor and the account has none yet. |
| 403 | `app_disabled` | The operator switched the app off (*Server › Verbindungen*). |
| 403 | `browser_only` | This route is only for the browser (see below). |

## What a device reaches

A device has its account's full member rights on:

- drawers and their contents
- tus uploads
- downloads, including the ZIP of a selection (`POST /api/drawers/{id}/zip` gives a ticket)
- previews and thumbnails, and a short-lived address to play a preview (see "Playing a preview")
- sharing (`/api/sharing/…`)
- guest links and mailboxes
- "new" and seen markers, and pickups
- `/api/live` (Server-Sent Events, the key is checked on every beat)
- "Recently added" (`GET /api/recent`) and what changed since an anchor (`GET /api/changes`)

It also reaches these account routes:

- `GET /api/auth/me`
- `PUT` and `DELETE /api/auth/avatar`
- `GET /api/me/room`
- `GET` and `PUT /api/me/notices`
- `PUT /api/me/zone`, `/api/me/language`, `/api/me/profile`
- `POST /api/me/whats-new/seen`

Everything else answers **403 `browser_only`**:

- the account's security: password, second factor, passkeys, sessions, providers, the address, the theme
- API keys
- every route of the operator
- the browser routes of the device module (`/api/app-pairing`, `/api/app-devices`, …)

## Drawers

`GET /api/drawers` returns the drawers and the limits the app checks before a file goes in:

```json
{"own": [{"id": 12, "name": "Fotos Sommer", "expires_at": "2026-12-17T10:00:00+00:00", "level": "owner",
          "bytes": 5, "files": 1, "new": 0, ...}],
 "shared": [{"id": 31, "level": "edit", "owner": {...}, "new": 2, ...}],
 "limits": {"longest_days": 90, "largest_file": 21474836480, "room": null,
            "guest_links": true, "mailbox_suggest": 5368709120},
 "room_used": 5}
```

- `limits.largest_file` is the limit per file.
- `limits.room` is the room of each account (`null` means no limit).
- `room_used` is what the own drawers take. A shared drawer counts against its owner's room, so the server checks that
  room itself when an upload starts.

### Making a drawer

To make a drawer, send `POST /api/drawers` with `Idempotency-Key`:

```http
POST /api/drawers
Authorization: Bearer trd_…
Idempotency-Key: <a new UUID per action>
Content-Type: application/json

{"name": "Fotos Sommer", "expires_at": "2026-12-17T10:00:00+00:00"}
```

The answer is `201` with the drawer. For a drawer that lasts, send `"expires_at": null, "content_days": 30`.

`GET /api/drawers/{id}` returns the drawer with `entries`, which holds files and folders with their `parent_id`.

To make a folder, send `POST /api/drawers/{id}/folders` with `{"name": "Strand", "parent_id": null}`, also with
`Idempotency-Key`.

### Idempotency-Key

Three requests make something, and each takes an `Idempotency-Key`: making a drawer, making a folder, and starting an
upload. Use a UUID, or 8 to 64 letters, digits, `-` and `_`.

The same key from the same account within 7 days gives the same thing again. There is never a second drawer and never
a "Fotos (2)".

| Case | Answer |
|---|---|
| Same key, same request | The thing made the first time. |
| Same key, another request | 409 `idempotency_key_reused` |
| Malformed key | 400 `invalid_input` with `fields: ["Idempotency-Key"]` |
| The drawer is gone since | 404 `not_found` |

Without the header nothing changes.

## Uploads (tus 1.0)

The extensions are `creation` and `termination`. Send each piece of 32 MB as its own `PATCH`.

```http
POST /api/uploads
Authorization: Bearer trd_…
Tus-Resumable: 1.0.0
Upload-Length: 104857600
Upload-Metadata: drawer MTI=,folder NDA=,name SU1HXzAwMDEuSEVJQw==
Idempotency-Key: 0b7c…
```

- `Upload-Metadata` takes base64 values:
  - `drawer` is required.
  - `folder` is optional; leave it out for the top of the drawer.
  - `name` is the file name.
- The answer is `201` with `Location: /api/uploads/{id}` and `Upload-Offset: 0`.
- For an empty file the answer is `Location: /api/uploads/done` with `Nextrans-Entry: <entry id>`, and the file is
  there at once.

### Sending pieces

```http
PATCH /api/uploads/{id}
Tus-Resumable: 1.0.0
Upload-Offset: 33554432
Content-Type: application/offset+octet-stream
```

- The answer is `204` with the new `Upload-Offset`.
- After the last byte the answer also carries `Nextrans-Entry`.
- A file with the same name gets " (2)", unless the upload is a retry under the same `Idempotency-Key`.

### Resuming

- `HEAD /api/uploads/{id}` returns `Upload-Offset` and `Upload-Length`.
- A piece that broke off half way keeps what arrived. Ask with `HEAD` and send the rest.
- A wrong offset gets `409` with `Upload-Offset` and the code `offset_mismatch`. This answer is the same every time and
  changes nothing.
- A device's upload stays open **for 7 days** after the last piece or `HEAD` (a browser's for 24 hours). Every `HEAD`
  and every `PATCH` starts the week anew.
- If the app starts the upload again with the same `Idempotency-Key`:
  - it gets the same `Location` and the current `Upload-Offset`;
  - if the file already arrived, it gets `Location: /api/uploads/done` and `Nextrans-Entry`;
  - if the upload was given up, a new one starts.
- An upload that arrived keeps answering for 7 days, also if the file was deleted since: `HEAD` returns
  `Upload-Offset` equal to `Upload-Length` and `Nextrans-Entry`, a `PATCH` gets the `409` with that offset. The file
  is there (or was); never send it again. A `404` means the upload is unknown: start again **under the same
  `Idempotency-Key`**.
- `DELETE /api/uploads/{id}` gives an upload up.

### Errors

| Status | Code | Meaning |
|---|---|---|
| 404 | `drawer_gone` | The drawer ran out or was deleted. |
| 404 | `folder_gone` | The folder was deleted. |
| 403 | `read_only` | The drawer is shared with the account for reading only. |
| 413 | `file_too_large` | The file is larger than `limits.largest_file`. |
| 413 | `room_full` | The owner's room is full. |
| 507 | `server_full` | The server's disk is full. |
| 422 | `name_invalid` | The name is not possible (empty, `/`, direction marks …). |
| 413 | `too_large` | A piece goes past `Upload-Length`. |
| 423 | `busy` | Another request writes this upload. Try again. |

## Sharing

- `PUT /api/sharing/drawer/{id}/people/{account_id}` with `{"level": "read" | "edit"}` shares a drawer with an
  account. The people to pick from come from `GET /api/sharing/drawer/{id}`.
- To skip the mail to the person, send `X-Nextrans-Share-Mail: off`. This works for devices as in the browser.
- For guest links and mailboxes, use `…/guest-link` and `…/mailbox` under `/api/drawers/{id}`, as on the web page.

### The guest link in one step

`POST /api/drawers/{id}/guest-link/ensure` with `Idempotency-Key` is "Gast-Link danach teilen": it gives the drawer's
link as it is (password, limit, picked up), or makes one without password and limit. It also works while files are
still being uploaded. In a drawer that stays, a new link holds 30 days (at most the longest duration).

```json
{"allowed": true, "https": true, "made": true,
 "link": {"url": "https://<guest address>/g/<token>", "readable": true, "password": false, "limit": null,
          "picked": 0, "used_up": false, "until": null}}
```

- `made` is `true` when this request made the link, `false` when the drawer had one.
- The same `Idempotency-Key` again gives the same answer and never makes a second link. If the link was revoked
  meanwhile, `link` is `null`; send a new key to make a new one.
- `link.url` is `null` (`readable: false`) when the server can no longer read the link's address; revoke it and make
  a new one.

Errors:

| Status | Code | Meaning |
|---|---|---|
| 403 | `owner_only` | Only the owner of the drawer may make its link. |
| 403 | `share_guest_off` | The operator does not allow links for guests. |
| 409 | `guest_needs_https` | The server has no HTTPS address for guests. |
| 404 | `not_found` | No such drawer for this account. |
| 409 | `idempotency_key_reused` | The key was used for another request. |

## Playing a preview

A player that fetches by itself (AVPlayer) cannot carry the key in a header. Ask for a short-lived address instead:
`POST /api/previews/entries/{id}/ticket` (no body).

```json
{"url": "/api/previews/entries/<id>/content?t=<ticket>",
 "expires_at": "2026-12-10T15:30:00+00:00"}
```

- Put `url` after the server's address and give it to the player as it is. It needs no header and answers ranges
  (`Range: bytes=…`, `206`) like the preview itself.
- For a HEIC photo, `url` names the picture the server makes of it (`…/view?s=<stamp>&t=<ticket>`).
- The address is valid for 6 hours (`expires_at`), long enough for a whole film. Requests after that fail; ask for a
  new address and hand it to the player.
- It belongs to this account, this file and this device. It stops working at once when the share is taken back, the
  drawer runs out, the file is deleted, the device is disconnected or the account is blocked.
- Asking for it and playing it is never a pickup and does not mark the file as seen. Opening the preview
  (`GET /api/previews/entries/{id}`) is what marks it as seen.
- `preview_ticket` in `features` says the server offers this. Without it, send the key in a header as before.

Errors when asking:

| Status | Code | Meaning |
|---|---|---|
| 404 | `not_found` | No such file for this account. |
| 404 | `no_preview` | The file has no preview that plays or shows (a text, a document). |
| 404 | `file_missing` | The file is not on the server. |

Errors when playing:

| Status | Code | Meaning |
|---|---|---|
| 403 | `ticket_invalid` | The address expired, belongs to another file, or the device, key or account behind it is out. Ask again. |
| 404 | `not_found` | The file was deleted, or the account no longer reaches its drawer. |

## Changes as they happen

`GET /api/live` is a stream of Server-Sent Events.

- An event `changed` carries nothing else. Ask the list and the open drawer again.
- The stream ends when the device is disconnected.
- If the stream is not there, ask every 15 seconds instead.

## Notifications

The device signs up with `PUT /api/app/1/push` `{"ticket": "…", "key": "…", "understands": [...]}` (module geraete).
The relay is `https://push.nexapps.dev`; every message is sealed for the device with the info `nextrans-push-v1`.
The person picks the kinds per device, in the app (`/api/app/1/push/kinds`) or in the browser under *Mein Konto ›
Hinweise*. They do not depend on the ticks of the mails.

| Kind | When | To whom |
|---|---|---|
| `new_files` | 15 minutes after the first new file of a drawer, with everything still unseen then | each person who sees the drawer, but not the one who added the files |
| `expiring` | once, 24 hours before a drawer expires (never for a drawer of a day or less, or one that stays) | the owner |
| `picked_up` | 15 minutes after the first pickup of a drawer | the owner |
| `mailbox` | 15 minutes after the first file a guest dropped into the mailbox, and when it is full | the owner |
| `shared` | right after a drawer is shared with the person | the person |
| `security` | a new device of the account was paired (module) | the account |
| `update` | a new version of nextrans is out (module) | operators |

A message (after unsealing) always has `type`, `title`, `text`, `account` and `server`. The fields for the tap:

```json
{"type": "new_files", "title": "Neues in „Urlaub Kroatien“", "text": "Ben hat 3 Dateien abgelegt.",
 "drawer": 31, "name": "Urlaub Kroatien", "count": 3, "account": 2, "server": "<server id>"}
```

| Kind | Fields besides the common ones |
|---|---|
| `new_files` | `drawer`, `name`, `count` |
| `expiring` | `drawer`, `name`, `expires_at` (ISO 8601, UTC) |
| `picked_up` | `drawer`, `name`, `count`, and `entry` when it was one file |
| `mailbox` | `drawer`, `name`, `count` (files that came), `full` (the mailbox is full) |
| `shared` | `drawer`, `name`, `level` (`read` or `edit`) |

`name` is the drawer's name, for a short form under the app lock. Only `expiring` has a collapse key
(`expiring-<drawer>`).

### Language and time zone

`PUT /api/app/1/device/locale` with `{"language": "de-DE", "time_zone": "Europe/Berlin"}` names the language and
zone of this device's notifications. Send it after pairing and whenever iOS changes them. Texts come in German or
English (every other language gets English); times such as the day and hour of `expiring` are in this zone. `null`
for either gives the account's back: the language of its mails and the zone its browser named. The answer repeats
what is kept; `GET /api/app/1/me` gives it as `locale`.

Errors: **422 `invalid_input`** with `fields: ["language"]` (not a language tag) or `["time_zone"]` (not a known
zone).

### The silent nudge

A device that lists `changed` in `understands` also gets a silent push (`content-available`, collapse `changed`,
nothing shown) when something it sees changed: a drawer, its entries, a share, "Neu". It comes at most once a minute
per account; several changes in that minute make one. Its message is `{"type": "changed", "title": "", "text": "",
"account": …, "server": …}`. On it, ask `GET /api/changes?since=<anchor>`. `changed` is not a kind to pick; it never
shows in the lists of kinds.

### The widgets

iOS 26 lets the server tell the widgets directly, without waking the app (WidgetKit push). Only with `widget_push` in
`features`:

- `PUT /api/app/1/widgets/push` `{"ticket": "…"}` names the relay's ticket for this device's widgets. It is another one
  than the ticket of the notifications. The same call again changes nothing. **204**.
- `DELETE /api/app/1/widgets/push`: no widget on this device any more. **204**. Disconnecting the device does it too.

The push carries nothing. On it, the widget asks the server itself. It comes when something the widgets *Zuletzt
abgelegt* and *Läuft bald ab* draw has changed: one of the newest files with its name, picture, "new" and drawer, how
many files there are and came that day, one of the next drawers to run out with its name, look, end and owner. A
folder, a pickup, a link or a drawer that merely gets closer to its end sends nothing; a drawer that ran out does.

It comes after 20 seconds of calm, after two minutes at the latest, and at most every five minutes per account. So an
upload of many files makes a few. The device that made the change itself is not told; it draws its widgets anew by
itself.

## Recently added

`GET /api/recent?limit=50&cursor=…` lists every file of every drawer the account sees, its own and those shared with
it, the newest first. Drawers that ran out are left out, and so are files of a drawer that stays once their days are
up. Folders are not lines of their own; each file names the folders it lies in. Opening the list marks nothing as
seen.

- `limit` is 1 to 200 (default 50).
- `next` is the cursor of the page after this one, `null` at the end. A file added meanwhile never pushes another
  one onto two pages; it shows at the top the next time the list is asked from the start.
- The order is the moment a file finished arriving. Renaming or moving keeps its place.

```json
{"items": [{"id": 412, "name": "IMG_0412.heic", "size": 2481203, "created_at": "2026-12-10T09:14:03.120000+00:00",
            "kind": "image", "thumb": "/api/previews/entries/412/thumb?s=<stamp>", "stamp": "<stamp>",
            "missing": false, "parent_id": 405, "folder": [{"id": 405, "name": "Fotos"}],
            "drawer": {"id": 31, "name": "Urlaub Kroatien", "color": "sky", "icon": "camera",
                       "expires_at": "2026-12-17T20:30:00+00:00", "content_days": null, "level": "edit",
                       "owner": {"id": 2, "name": "Anna", "avatar": null, "gone": false}},
            "added_by": {"id": 3, "name": "Ben", "avatar": null, "gone": false},
            "via_mailbox": false, "guest_name": "", "new": true}],
 "next": "1765357443120000.412"}
```

- `kind` is what the preview makes of the file by its bytes: `image` (HEIC and SVG included), `video`, `audio`,
  `pdf`, `text` or `none`. `thumb` is set for pictures only.
- `added_by` is `null` for a guest through the mailbox (`via_mailbox`, `guest_name`) and for an account deleted for
  good.
- `new` is "Neu" for this account: someone else added it, and it was not opened yet.

Errors: **422 `invalid_input`** with `fields: ["cursor"]` or `["limit"]`.

## Changes since an anchor

`GET /api/changes?since=<anchor>` returns everything that changed for the account since the anchor, with a new
anchor to keep for the next call. Without `since` the answer is everything (`"full": true`): every drawer the account
sees with all its entries. Start with that, then ask with the anchor of the last answer.

```json
{"anchor": "<epoch>-1532", "full": false,
 "drawers": [{"id": 31, "name": "Urlaub Kroatien", "level": "edit", "expires_at": "2026-12-17T20:30:00+00:00",
              "files": 12, "bytes": 48213004, "new": 1, "…": "…"}],
 "entries": [{"drawer_id": 31, "id": 412, "parent_id": 405, "kind": "file", "name": "IMG_0412.heic", "new": true,
              "…": "…"}],
 "complete": [31],
 "gone": [{"id": 27, "reason": "unshared"}],
 "gone_entries": [{"id": 398, "drawer_id": 31}],
 "limits": {"…": "…"}, "room_used": 1048576}
```

- **`drawers`**: the head of every drawer that changed, as `GET /api/drawers/{id}` gives it without `entries`,
  `limits` and `room_used`. Name, colour, symbol, expiry, the people it is shared with, a guest link, a mailbox,
  "Neu" and the counts all count as a change.
- **`entries`**: files and folders made, renamed, moved, marked "Neu" or seen, or picked up, each with its
  `drawer_id`, as the entries of `GET /api/drawers/{id}` (with `picked` for the owner and "Bearbeiten" only).
- **`complete`**: drawers new to the account (shared with it, or its level changed). All their entries are in
  `entries`; drop any entry of such a drawer the app kept that is not among them.
- **`gone`**: drawers that left the account's view. `reason` is `deleted`, `expired` or `unshared` (the share was
  taken back or the account left it). A drawer shared again before the app asked shows in `drawers`, not here.
- **`gone_entries`**: files and folders deleted, or gone because their days in a drawer that stays were up. When a
  whole drawer goes, its entries are not listed one by one.

Apply in this order: `drawers`, `entries`, `complete`, `gone`, `gone_entries`. The answer is at least once: a change
may come again with the next anchor, and applying it twice changes nothing. A change the account cannot see never
shows.

**410 `anchor_expired`** means the anchor is unknown, malformed, from a restored backup, or older than the
30 days that deletions are kept. Throw away what the app kept and ask without `since`.
