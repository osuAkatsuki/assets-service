# assets-service
A service for managing static content.

Responsible for distributing user avatars and profile backgrounds from S3, and for deleting them. akatsuki-api writes
those to S3 directly. Pictures sent to [the upload endpoint](#uploads) are stored in Cloudflare R2 instead, and aren't
shown anywhere yet.

| Address | Picture | Kept by browsers |
|---|---|---|
| `a.akatsuki.gg/1001` | The avatar as it was stored. The game uses this one. | Yes, but they ask each time whether it changed |
| `a.akatsuki.gg/136/1001` | A WebP of at most 136 × 136 pixels, for lists | For 5 minutes |
| `a.akatsuki.gg/256/1001` | A WebP of at most 256 × 256 pixels | Yes, but they ask each time whether it changed |

The small ones are made when they're first asked for, and kept in memory, up to 64 MB. S3 is still asked each time whether
the avatar changed. Those that are animated, or that can't be read, are sent as they were
stored.

For performance reasons, eventually this should likely be redesigned to proxy to a CDN.

## Uploads

`POST /api/v1/uploads` stores a picture that a player uploaded, and answers with the upload's `id`, a UUID. Only our own
services can call it, with the `X-Api-Key` header. They check whether the player may upload it, and save the `id` where
it's shown.

| Form field | |
|---|---|
| `type` | `avatar` |
| `file` | A PNG, JPEG, GIF or WebP of at most 10 MB, 4096 pixels on each side and 12 megapixels |
| `uploaded_by_user_id`, `ip_address`, `user_agent` | Who sent it. They're kept for reports of abuse. |

A picture that can't be used is answered with 422 and the `code` `too_big` or `not_a_picture`.

Every upload has a row in the `uploads` table of [mysql-database](https://github.com/osuAkatsuki/mysql-database), and these
files in Cloudflare R2:

| Bucket | File | |
|---|---|---|
| `R2_BUCKET_NAME` | `uploads/<id>/136.webp`, `uploads/<id>/256.webp` | What players get: the middle of the picture, as a square of at most that many pixels. They never change, so they can be kept forever. |
| `R2_ORIGINALS_BUCKET_NAME` | `<id>` | The file as it was sent, only for reports of abuse. It can tell where a photo was taken, so this bucket must never be public. |
