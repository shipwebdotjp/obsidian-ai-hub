"""Small-scale validation tooling for desk-camera activity classification.

This package is intentionally isolated from production activity logging,
SQLite storage, planner candidates, and schedulers. It only writes under the
configured validation output directory (by default ``logs/activity_camera_validation``).
"""
