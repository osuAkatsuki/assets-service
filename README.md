# assets-service
A service for managing static content.

Responsible for distributing user avatars and profile backgrounds from S3, and for deleting them. Uploads don't go
through this service: akatsuki-api writes them to S3 directly.

| Address | Picture | Kept by browsers |
|---|---|---|
| `a.akatsuki.gg/1001` | The avatar as it was stored. The game uses this one. | Yes, but they ask each time whether it changed |
| `a.akatsuki.gg/136/1001` | A WebP of at most 136 × 136 pixels, for lists | For 5 minutes |
| `a.akatsuki.gg/256/1001` | A WebP of at most 256 × 256 pixels | Yes, but they ask each time whether it changed |

The small ones are made when they're first asked for, and kept in memory, up to 64 MB. S3 is still asked each time whether
the avatar changed. Those that are animated, or that can't be read, are sent as they were
stored.

For performance reasons, eventually this should likely be redesigned to proxy to a CDN.
