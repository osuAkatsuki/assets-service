# assets-service
A service for managing static content.

Responsible for storing, distributing and deleting user avatars, profile backgrounds, and the icons and backgrounds of clans.

| Address | Picture | Kept by browsers |
|---|---|---|
| `a.akatsuki.gg/1001` | The avatar as it was stored. The game uses this one. | Yes, but they ask each time whether it changed |
| `a.akatsuki.gg/136/1001` | A WebP of at most 136 × 136 pixels, for lists | For 5 minutes |
| `a.akatsuki.gg/256/1001` | A WebP of at most 256 × 256 pixels | Yes, but they ask each time whether it changed |

The small ones are made when they're first asked for, and kept in memory, up to 64 MB. S3 is still asked each time whether
the avatar changed. Those that are animated, or that can't be read, are sent as they were
stored.

Cloudflare keeps those that the game uses for a year, and only asks this service for the ones it doesn't have. Changing or
removing an avatar clears it there. Cloudflare also keeps the default avatar for each player who has none, so after replacing that file, clear
everything of `a.akatsuki.gg` in Cloudflare's dashboard (Caching → Configuration → Custom Purge → Hostname).

## Changing pictures

Only our own services can do this, with the `X-Api-Key` header. They check that the player may do it.

`PUT` makes a picture the new one, and answers with its `upload_id`, a UUID. `DELETE` removes it.

| Address | |
|---|---|
| `/api/v1/users/<id>/avatar` | Removing it also deletes the files of those the player had before. |
| `/api/v1/users/<id>/profile-background` | The same |
| `/api/v1/clans/<id>/icon`, `/api/v1/clans/<id>/background` | Removing it only deletes the files of the one that the clan shows. |

| Form field | |
|---|---|
| `file` | A PNG, JPEG, GIF or WebP of at most 10 MB, 4096 pixels on each side and 12 megapixels |
| `ip_address`, `user_agent` | What the player sent it with. They're kept for reports of abuse. |
| `uploaded_by_user_id` | Only for clans |
| `keep_animation` | Only for profile backgrounds. `true` keeps a GIF animated, with at most 2000 frames and 200 megapixels altogether. Everywhere else, only the first frame is used. |

| Answer | `code` | |
|---|---|---|
| 422 | `too_big`, `not_a_picture` | The picture can't be used. |
| 503 | `busy`, `service_unavailable` | It's worth trying again. |
| 404 | `user_not_found`, `clan_not_found` | |

Removing keeps the originals. If it answers with an error, it can be sent again.

## Uploads

Every picture that a player sends is an upload: a row in the `uploads` table of
[mysql-database](https://github.com/osuAkatsuki/mysql-database), which stays when the picture is replaced or removed.
`users.avatar_upload_id`, `profile_backgrounds.upload_id`, `clans.icon_upload_id` and `clans.background_upload_id` say which
one is shown. The files are in Cloudflare R2, and the game's copy of an avatar is in S3:

| Bucket | File | |
|---|---|---|
| `R2_BUCKET_NAME` | `uploads/<upload id>/136.webp`, `/256.webp` | Avatars: the middle of the picture, as a square of at most that many pixels. Clan icons only have the larger one. |
| `R2_BUCKET_NAME` | `uploads/<upload id>/1200.webp`, `/2400.webp` | Backgrounds: the whole picture, at most that many pixels wide. An animated one has its own size in both. |
| `R2_ORIGINALS_BUCKET_NAME` | `<upload id>` | The file as it was sent, only for reports of abuse. It can tell where a photo was taken, so this bucket must never be public. |
| `AWS_S3_BUCKET_NAME` | `avatars/<user id>.png` | The same square of at most 256 pixels as a PNG. `a.akatsuki.gg` sends this one. |
