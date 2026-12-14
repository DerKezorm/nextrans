# Third-party software

nextrans itself is under the AGPL-3.0 (`LICENSE`). This lists what it brings along from others and that is not
fetched by the package managers alone: files that lie in this repository or go into the image as they are.

| What | Where | Authors | Licence | Text |
|---|---|---|---|---|
| Lucide icons in the interface (`lucide-react`) | in the built frontend | Lucide Contributors, Cole Bemis (Feather) | ISC | `frontend/public/licenses/lucide.txt` |
| Inter for the interface (`@fontsource-variable/inter`) | in the built frontend | The Inter Project Authors | OFL-1.1 | `frontend/public/licenses/fonts.txt` |
| SQLite 3.54.1, the database, built from sqlite.org's source by `docker/sqlite.sh` (instead of Debian's older library) | `/usr/local/lib/libsqlite3.so.0` in the image | The SQLite developers (sqlite.org) | Public Domain | none needed, see https://sqlite.org/copyright.html |

## Python packages with a binary inside

| Package | What it does here | Licence |
|---|---|---|
| Pillow | reads and makes pictures (profile pictures, the small pictures of the preview) | MIT-CMU |
| pillow-heif | reads HEIC profile pictures and photos from iPhones for the preview; BSD-3-Clause for its own code, the binary wheels are **GPLv2** as a whole, see below | BSD-3-Clause / GPL-2.0 |

### HEIC pictures: pillow-heif and the libraries it brings

Its binary wheels, and so the container image, contain:

| Library | Licence |
|---|---|
| libheif | LGPL-3.0 |
| libde265 | LGPL-3.0 |
| x265 | GPL-2.0-or-later |

The wheel ships these notices in `pillow_heif-*.dist-info/licenses/`. GPL-2.0-or-later and LGPL-3.0 may be combined
with an AGPL-3.0 work, and the source of every part is public.

## Python packages added by features

| Package | What it does here | Licence |
|---|---|---|
| tzdata 2026.6 | the time zones by name, so that every account's own zone counts | Apache-2.0 |

## Frontend packages added by features

| Package | What it does here | Licence |
|---|---|---|
| pdfjs-dist 6.4.299 (PDF.js, draws the pages of a PDF in the preview; its worker is a file of the build) | Apache-2.0 |

## Programs in the image

| Program | What it does here | Licence |
|---|---|---|
| gosu (Debian `gosu`) | drops root at the start, so nextrans runs as `PUID`/`PGID` | Apache-2.0 |
| curl (Debian `curl`) | the container's health check | curl (MIT-style) |

The other dependencies are listed in `backend/requirements.txt` and `frontend/package.json` and come with their own
licence files; the About page names the main ones.
