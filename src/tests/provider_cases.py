"""Known live media limitations, shared by CLI and desktop diagnostics."""

# Keep general queue, settings and recovery checks independent of the
# PornHub short. The YouJizz sample has multiple HLS segments at 240p and 480p.
HLS_TEST_PROVIDER = "youjizz"

MANUAL_PROVIDERS = {
    "spankbang": "Current HLS fixture references CDN segments returning HTTP 404; verify playback manually",
}
