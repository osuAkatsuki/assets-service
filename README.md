# assets-service
A service for managing static content.

Responsible for distributing user avatars and profile backgrounds from S3, and for deleting them. Uploads don't go
through this service: akatsuki-api writes them to S3 directly.

For performance reasons, eventually this should likely be redesigned to proxy to a CDN.
