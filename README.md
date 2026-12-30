# assets-service
A service for managing static content.

Responsible for storing, distributing and deleting user avatars, and for distributing and deleting profile backgrounds,
which akatsuki-api writes to S3 directly.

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

## Changing avatars

Only our own services can do this, with the `X-Api-Key` header. They check that the player may do it.

`PUT /api/v1/users/<id>/avatar` makes a picture the player's avatar, and answers with its `upload_id`, a UUID.

| Form field | |
|---|---|
| `file` | A PNG, JPEG, GIF or WebP of at most 10 MB, 4096 pixels on each side and 12 megapixels |
| `ip_address`, `user_agent` | What the player sent it with. They're kept for reports of abuse. |

| Answer | `code` | |
|---|---|---|
| 422 | `too_big`, `not_a_picture` | The picture can't be used. |
| 503 | `busy`, `service_unavailable` | It's worth trying again. |
| 404 | `user_not_found` | |

`DELETE /api/v1/users/<id>/avatar` removes the player's avatar, and the files of those they had before. Only the originals
stay. If it answers with an error, it can be sent again.

## Uploads

Every avatar that a player sends is an upload: a row in the `uploads` table of
[mysql-database](https://github.com/osuAkatsuki/mysql-database), which stays when the avatar is replaced or removed.
`users.avatar_upload_id` says which one a player shows. Its files are in Cloudflare R2, and the game's copy is in S3:

| Bucket | File | |
|---|---|---|
| `R2_BUCKET_NAME` | `uploads/<upload id>/136.webp`, `uploads/<upload id>/256.webp` | The middle of the picture, as a square of at most that many pixels. They never change, so they can be kept forever. |
| `R2_ORIGINALS_BUCKET_NAME` | `<upload id>` | The file as it was sent, only for reports of abuse. It can tell where a photo was taken, so this bucket must never be public. |
| `AWS_S3_BUCKET_NAME` | `avatars/<user id>.png` | The same square of at most 256 pixels as a PNG. `a.akatsuki.gg` sends this one. |
