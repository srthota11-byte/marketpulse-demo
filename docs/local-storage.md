# Local storage, backup and recovery

Use a trusted operator-owned directory for private application databases, settings and credentials. On POSIX, new database files and exports use owner-only modes. The application preserves existing permissions. Verify existing files and directories and change their permissions deliberately if they are shared more broadly than intended. SQLite files, journals and backups are plaintext. Prefer OS volume encryption for machines storing private financial records.

Database opens require a regular file and ordinary SQLite sidecars. The SQLite connection enables foreign keys and waits briefly for legitimate writers. The recorder coordinates through a database lease. Keep writable parent directories under the operator's control. Checks on existing paths do not provide isolation from concurrent processes with equivalent filesystem privileges.

## Online backup

Choose an unused local destination on a trusted volume. Use SQLite's online backup operation so a committed snapshot includes records currently represented in the journal. Use a copy for inspection and recovery rehearsals.

```sh
umask 077
mkdir -p local/backups
source_db=local/application.sqlite3
backup_db=local/backups/application-copy.sqlite3
test ! -e "$backup_db" && sqlite3 -readonly "$source_db" ".backup '$backup_db'"
sqlite3 -readonly "$backup_db" 'PRAGMA integrity_check; PRAGMA foreign_key_check;'
```

Expected output is `ok` from the integrity check and no foreign-key rows. If the destination already exists, choose another path. Keep backup checksums and provider permission records private.

## Verify recovery first

1. Stop the recorder before planning a replacement. Preserve the original database, sidecars and associated settings.
2. Verify the backup's integrity and foreign keys. Open a disposable copy using `marketpulse serve --db` and confirm source identity, alert and event evidence, preferences, and any locked study data.
3. Point MarketPulse at the verified replacement file. Restart the operator's recorder only after reviewing source scope and confirming that another recorder does not own the database.

Synthetic bundles require new directories and bounded output files. A bundle's manifest is written last. Explicitly rerunning a synthetic research report can replace an identified operator-owned report atomically. Other existing files are preserved. Treat a folder without a manifest as incomplete. Use a fresh directory on retries. Provider data and real evaluation outputs remain subject to their original permissions. [Security policy](../SECURITY.md)
