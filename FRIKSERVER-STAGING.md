# FrikServer staging only

This image builds the Creator web cockpit on 5050, not automated publishing jobs.
Initial CI is restricted to `frikserver-staging`; no live deploy trigger or secrets.
The unit suite is network-isolated and the smoke uses disposable private PostgreSQL
and the public legal page `/terms`. Only passing images publish an exact Git SHA tag.

Runtime:
- Provide an isolated PostgreSQL DATABASE_URL; do not use the Mac production DB.
- Keep CREATOR_AUTH_REQUIRED=true, all provider DRY_RUN flags true, and FAN_COMMENT_AUTO_REPLY=false in staging. Do not configure actual OAuth, AWS, publishing or model credentials in staging.
- Restrict Creator to loopback/private access. Configure Google OAuth and HTTPS secure cookies only at reviewed real-service cutover; app must have durable session secret.
- Mount `/app/instance` (uploads, session secret, OAuth token files), owner UID 1000; audit and migrate only authorized durable files after backup. Existing database artifact paths may reference the Mac and need safe rewrite/mount design.
- Canon sources, studio visual references and sample/social import paths currently contain hardcoded macOS paths. Review/parameterize and mount verified appropriate read-only archives before enabling those functions. Do not copy real media or archive assets during synthetic staging.
- ffmpeg is included; external generator CLI/auth remains separate. Don't enable comment polling, daily autopilot or other launchd jobs during staging. Review worker ownership and idempotence before migrating.
- Creator initializes/changes its own tables on boot. Check schema owner and take a database backup before a real migration. A separate staging database with synthetic data is mandatory.
