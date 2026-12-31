"""PocketBase migrations shared by the desktop and embedded runtimes.

Keep released filenames and JavaScript unchanged. Append schema changes in
filename order so fresh installs and upgrades apply the same migrations.
"""

HISTORY = (
    "202608280000_create_download_tracking.js",
    r'''
migrate((app) => {
    const origins = new Collection({
        id: "pf_origins_0001",
        type: "base",
        name: "origin_iterators",
        fields: [
            { type: "text", name: "url", required: true },
            { type: "text", name: "name", required: true },
        ],
        indexes: [
            "CREATE UNIQUE INDEX idx_origin_iterators_url ON origin_iterators (url)",
        ],
    })
    app.save(origins)

    const videos = new Collection({
        id: "pf_videos__0001",
        type: "base",
        name: "video_records",
        fields: [
            { type: "text", name: "url", required: true },
            { type: "text", name: "title" },
            { type: "text", name: "video_id" },
            { type: "text", name: "author" },
            { type: "text", name: "length" },
            { type: "text", name: "thumbnail_url" },
            { type: "date", name: "publish_date" },
            { type: "text", name: "status" },
            { type: "json", name: "tags" },
            { type: "json", name: "qualities" },
            { type: "text", name: "identifier" },
            { type: "text", name: "output_path" },
            { type: "text", name: "selected_quality" },
            { type: "number", name: "file_size_mb" },
            { type: "date", name: "downloaded_at" },
            { type: "bool", name: "is_hls" },
            { type: "json", name: "missing_segments" },
            { type: "bool", name: "is_from_account" },
            { type: "text", name: "origin_iterator_url" },
            {
                type: "relation",
                name: "origin_iterator",
                collectionId: "pf_origins_0001",
                cascadeDelete: false,
                maxSelect: 1,
            },
        ],
        indexes: [
            "CREATE UNIQUE INDEX idx_video_records_url ON video_records (url)",
            "CREATE INDEX idx_video_records_status ON video_records (status)",
            "CREATE INDEX idx_video_records_origin ON video_records (origin_iterator)",
        ],
    })
    app.save(videos)
}, (app) => {
    app.delete(app.findCollectionByNameOrId("video_records"))
    app.delete(app.findCollectionByNameOrId("origin_iterators"))
})
'''.lstrip(),
)

CREATOR_DASHBOARD = (
    "202611140000_creator_dashboard.js",
    r'''
migrate((app) => {
    app.save(new Collection({
        name: "creator_subscriptions", type: "base",
        fields: [
            {type: "text", name: "url", required: true},
            {type: "text", name: "provider", required: true},
            {type: "text", name: "status"},
            {type: "text", name: "error"},
            {type: "text", name: "last_scan"},
            {type: "bool", name: "automatic"},
        ], indexes: ["CREATE UNIQUE INDEX idx_creator_url ON creator_subscriptions (url)"]
    }))
    app.save(new Collection({
        name: "creator_items", type: "base",
        fields: [
            {type: "text", name: "subscription", required: true},
            {type: "text", name: "identity", required: true},
            {type: "text", name: "url", required: true},
            {type: "text", name: "title"},
            {type: "text", name: "status"},
            {type: "text", name: "job"},
            {type: "text", name: "error"},
        ], indexes: ["CREATE UNIQUE INDEX idx_creator_membership ON creator_items (subscription, identity)"]
    }))
}, (app) => {
    app.delete(app.findCollectionByNameOrId("creator_items"))
    app.delete(app.findCollectionByNameOrId("creator_subscriptions"))
})
''',
)

# Preserve existing subscriptions and items from the original dashboard.
CREATOR_LIBRARY = (
    "202611160000_creator_library.js",
    r'''
migrate((app) => {
    const subscriptions = app.findCollectionByNameOrId("creator_subscriptions")
    for (const name of ["name", "kind", "mode", "folder", "quality", "last_success"]) subscriptions.fields.add(new TextField({name}))
    for (const name of ["startup", "baseline"]) subscriptions.fields.add(new BoolField({name}))
    app.save(subscriptions)
    const history = app.findCollectionByNameOrId("video_records")
    history.indexes = history.indexes.concat(["CREATE INDEX idx_video_records_video_id ON video_records (video_id)"])
    app.save(history)
    app.save(new Collection({name: "creator_videos", type: "base", fields: [
        {type: "text", name: "identity", required: true}, {type: "text", name: "url", required: true},
        {type: "text", name: "provider"}, {type: "text", name: "title"},
        {type: "text", name: "duration"}, {type: "text", name: "published"}, {type: "text", name: "status"},
        {type: "text", name: "job"}, {type: "text", name: "error"}, {type: "text", name: "owner"},
        {type: "text", name: "output_path"}, {type: "text", name: "quality"},
        {type: "number", name: "progress"}, {type: "json", name: "snapshot"}
    ], indexes: ["CREATE UNIQUE INDEX idx_creator_video_identity ON creator_videos (identity)",
                 "CREATE INDEX idx_creator_video_state ON creator_videos (status)"]}))
    app.save(new Collection({name: "creator_memberships", type: "base", fields: [
        {type: "relation", name: "subscription", collectionId: subscriptions.id, maxSelect: 1, cascadeDelete: true, required: true},
        {type: "relation", name: "video", collectionId: app.findCollectionByNameOrId("creator_videos").id, maxSelect: 1, required: true},
        {type: "bool", name: "ignored"}, {type: "text", name: "first_seen"}, {type: "text", name: "last_seen"}
    ], indexes: ["CREATE UNIQUE INDEX idx_creator_member ON creator_memberships (subscription, video)"]}))
    app.save(new Collection({name: "creator_scans", type: "base", fields: [
        {type: "relation", name: "subscription", collectionId: subscriptions.id, maxSelect: 1, cascadeDelete: true},
        {type: "text", name: "trigger"}, {type: "text", name: "started"}, {type: "text", name: "finished"},
        {type: "text", name: "status"}, {type: "text", name: "error"}, {type: "number", name: "discovered"}
    ]}))
    for (const old of app.findAllRecords("creator_items")) {
        let subscription
        try { subscription = app.findRecordById("creator_subscriptions", old.getString("subscription")) } catch (_) { continue }
        const prefix = subscription.getString("provider").toLowerCase() + ":video:"
        const previous = old.getString("identity")
        const identity = previous.startsWith(prefix) ? previous : prefix + previous
        let video
        try { video = app.findFirstRecordByData("creator_videos", "identity", identity) } catch (_) {
            video = new Record(app.findCollectionByNameOrId("creator_videos"))
            for (const name of ["url", "title", "job", "error"]) video.set(name, old.getString(name))
            video.set("identity", identity); video.set("provider", subscription.getString("provider"))
            video.set("status", old.getString("status") === "completed" ? "completed" : "new")
            app.save(video)
        }
        const member = new Record(app.findCollectionByNameOrId("creator_memberships"))
        member.set("subscription", subscription.id); member.set("video", video.id); app.save(member)
    }
    app.save(new Collection({name: "creator_source_counts", type: "view", viewQuery: `
        SELECT s.id, COUNT(m.id) AS total,
            COALESCE(SUM(CASE WHEN m.ignored = 0 AND v.status = 'new' THEN 1 ELSE 0 END),0) AS new_count,
            COALESCE(SUM(CASE WHEN m.ignored = 0 AND v.status IN ('pending','preparing','queued') THEN 1 ELSE 0 END),0) AS pending,
            COALESCE(SUM(CASE WHEN m.ignored = 0 AND v.status = 'downloading' THEN 1 ELSE 0 END),0) AS downloading,
            COALESCE(SUM(CASE WHEN m.ignored = 0 AND v.status = 'paused' THEN 1 ELSE 0 END),0) AS paused,
            COALESCE(SUM(CASE WHEN m.ignored = 0 AND v.status = 'failed' THEN 1 ELSE 0 END),0) AS failed,
            COALESCE(SUM(CASE WHEN m.ignored = 0 AND v.status = 'completed' THEN 1 ELSE 0 END),0) AS completed,
            COALESCE(SUM(CASE WHEN m.ignored = 1 THEN 1 ELSE 0 END),0) AS ignored
        FROM creator_subscriptions s LEFT JOIN creator_memberships m ON m.subscription = s.id
        LEFT JOIN creator_videos v ON v.id = m.video GROUP BY s.id
    `}))
}, (app) => {
    for (const name of ["creator_source_counts", "creator_scans", "creator_memberships", "creator_videos"]) app.delete(app.findCollectionByNameOrId(name))
})
''',
)

SCAN_PROGRESS = (
    "202611180000_creator_scan_progress.js",
    r'''
migrate((app) => {
    const sources = app.findCollectionByNameOrId("creator_subscriptions")
    for (const name of ["scan_pages", "scan_discovered"]) sources.fields.add(new NumberField({name}))
    app.save(sources)
    const scans = app.findCollectionByNameOrId("creator_scans")
    scans.fields.add(new NumberField({name: "pages"}))
    scans.fields.add(new BoolField({name: "premium"}))
    app.save(scans)
}, (app) => {
    const sources = app.findCollectionByNameOrId("creator_subscriptions")
    for (const name of ["scan_pages", "scan_discovered"]) sources.fields.removeByName(name)
    app.save(sources)
    const scans = app.findCollectionByNameOrId("creator_scans")
    for (const name of ["pages", "premium"]) scans.fields.removeByName(name)
    app.save(scans)
})
''',
)

DOWNLOAD_INTEGRITY = (
    "202611190000_download_integrity.js",
    r'''
migrate((app) => {
    for (const name of ["creator_videos", "video_records"]) {
        const collection = app.findCollectionByNameOrId(name)
        for (const field of ["sha256", "integrity", "integrity_checked"])
            collection.fields.add(new TextField({name: field}))
        app.save(collection)
    }
}, (app) => {
    for (const name of ["creator_videos", "video_records"]) {
        const collection = app.findCollectionByNameOrId(name)
        for (const field of ["sha256", "integrity", "integrity_checked"])
            collection.fields.removeByName(field)
        app.save(collection)
    }
})
''',
)

INTEGRITY_FINGERPRINT = (
    "202611200000_integrity_fingerprint.js",
    r'''
migrate((app) => {
    for (const name of ["creator_videos", "video_records"]) {
        const collection = app.findCollectionByNameOrId(name)
        collection.fields.add(new JSONField({name: "file_fingerprint"}))
        app.save(collection)
    }
}, (app) => {
    for (const name of ["creator_videos", "video_records"]) {
        const collection = app.findCollectionByNameOrId(name)
        collection.fields.removeByName("file_fingerprint")
        app.save(collection)
    }
})
''',
)

MIGRATIONS = (
    HISTORY,
    CREATOR_DASHBOARD,
    CREATOR_LIBRARY,
    SCAN_PROGRESS,
    DOWNLOAD_INTEGRITY,
    INTEGRITY_FINGERPRINT,
)
