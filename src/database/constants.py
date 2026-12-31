"""PocketBase collection names and local service identity."""

from . import migrations

SUPERUSER_EMAIL = "porn-fetch@localhost.invalid"

ORIGIN_COLLECTION = "origin_iterators"
VIDEO_COLLECTION = "video_records"
CREATOR_COLLECTION = "creator_subscriptions"
CREATOR_ITEM_COLLECTION = "creator_items"  # Legacy dashboard rows retained for upgrades.
CREATOR_VIDEO_COLLECTION = "creator_videos"
CREATOR_MEMBERSHIP_COLLECTION = "creator_memberships"
CREATOR_SCAN_COLLECTION = "creator_scans"
CREATOR_COUNTS_VIEW = "creator_source_counts"

# Compatibility for callers preparing a pre-library database.
MIGRATION_NAME, _SCHEMA_MIGRATION = migrations.HISTORY
CREATOR_MIGRATION_NAME, CREATOR_MIGRATION = migrations.CREATOR_DASHBOARD
