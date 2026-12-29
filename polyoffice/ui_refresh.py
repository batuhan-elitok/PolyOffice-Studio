"""Read-only SQLite change stamps for UI invalidation, not authorization."""

def revision(db):
    """Track this connection's writes and other connections' committed writes.

    data_version is meaningful only on the same connection over time.
    total_changes may also increment for rolled-back writes; extra refreshes
    are harmless. No cached stamp is used for security or dispatch decisions.
    """
    return (db.execute('PRAGMA data_version').fetchone()[0], db.total_changes)
