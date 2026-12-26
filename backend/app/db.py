"""Asynchronous SQLite persistence layer for DoorbellCentral."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json
import logging
from pathlib import Path
from typing import Any, Dict, List, Optional, Set
import uuid

import aiosqlite

from app.config import Settings
from app.security import (
    generate_pairing_code,
    generate_secret_token,
    hash_password,
    hash_token,
    normalize_pairing_code,
    verify_token_hash,
)

logger = logging.getLogger("central.db")


def utc_now_iso() -> str:
    """Returns the current UTC timestamp formatted as ISO-8601 without microseconds."""
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


SCHEMA_SQL = """
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS gates (
    id TEXT PRIMARY KEY,
    display_name TEXT NOT NULL,
    secret_hash TEXT NOT NULL,
    ring_timeout_sec INTEGER NOT NULL DEFAULT 45,
    transfer_timeout_sec INTEGER NOT NULL DEFAULT 20,
    auto_hangup_after_open_sec REAL NOT NULL DEFAULT 3.0,
    transfer_fallback_to_caller INTEGER NOT NULL DEFAULT 1,
    mailbox_enabled INTEGER NOT NULL DEFAULT 0,
    mailbox_has_mail INTEGER NOT NULL DEFAULT 0,
    mailbox_updated_at TEXT,
    enabled INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS groups (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL UNIQUE,
    description TEXT NOT NULL DEFAULT '',
    can_open_without_ring INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS group_gates (
    group_id INTEGER NOT NULL REFERENCES groups(id) ON DELETE CASCADE,
    gate_id TEXT NOT NULL REFERENCES gates(id) ON DELETE CASCADE,
    PRIMARY KEY (group_id, gate_id)
);

CREATE TABLE IF NOT EXISTS devices (
    id TEXT PRIMARY KEY,
    user_name TEXT NOT NULL,
    up_endpoint TEXT NOT NULL,
    auth_token_hash TEXT NOT NULL UNIQUE,
    enabled INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL,
    last_seen_at TEXT
);

CREATE TABLE IF NOT EXISTS device_groups (
    device_id TEXT NOT NULL REFERENCES devices(id) ON DELETE CASCADE,
    group_id INTEGER NOT NULL REFERENCES groups(id) ON DELETE CASCADE,
    PRIMARY KEY (device_id, group_id)
);

CREATE TABLE IF NOT EXISTS gate_buttons (
    gate_id TEXT NOT NULL REFERENCES gates(id) ON DELETE CASCADE,
    button_id TEXT NOT NULL,
    display_name TEXT NOT NULL,
    serial_code_hint TEXT NOT NULL DEFAULT '',
    PRIMARY KEY (gate_id, button_id)
);

CREATE TABLE IF NOT EXISTS gate_button_groups (
    gate_id TEXT NOT NULL,
    button_id TEXT NOT NULL,
    group_id INTEGER NOT NULL REFERENCES groups(id) ON DELETE CASCADE,
    PRIMARY KEY (gate_id, button_id, group_id),
    FOREIGN KEY (gate_id, button_id) REFERENCES gate_buttons(gate_id, button_id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS routing_rules (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    gate_id TEXT NOT NULL REFERENCES gates(id) ON DELETE CASCADE,
    button_id TEXT DEFAULT NULL,
    name TEXT NOT NULL,
    priority INTEGER NOT NULL DEFAULT 10,
    days_json TEXT NOT NULL,
    start_time TEXT NOT NULL,
    end_time TEXT NOT NULL,
    notification_channel TEXT NOT NULL DEFAULT '',
    enabled INTEGER NOT NULL DEFAULT 1
);

CREATE TABLE IF NOT EXISTS routing_steps (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    rule_id INTEGER NOT NULL REFERENCES routing_rules(id) ON DELETE CASCADE,
    step_order INTEGER NOT NULL,
    delay_sec INTEGER NOT NULL DEFAULT 0,
    group_id INTEGER NOT NULL REFERENCES groups(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS mailbox_routes (
    gate_id TEXT NOT NULL REFERENCES gates(id) ON DELETE CASCADE,
    group_id INTEGER NOT NULL REFERENCES groups(id) ON DELETE CASCADE,
    PRIMARY KEY (gate_id, group_id)
);

CREATE TABLE IF NOT EXISTS pairing_tokens (
    code TEXT PRIMARY KEY,
    suggested_user_name TEXT NOT NULL,
    group_ids_json TEXT NOT NULL,
    created_at TEXT NOT NULL,
    expires_at TEXT NOT NULL,
    used_at TEXT,
    used_by_device_id TEXT
);

CREATE TABLE IF NOT EXISTS system_settings (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS event_logs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    timestamp TEXT NOT NULL,
    gate_id TEXT,
    call_id TEXT,
    event_type TEXT NOT NULL,
    actor_device_id TEXT,
    actor_name TEXT,
    details_json TEXT NOT NULL DEFAULT '{}'
);

CREATE INDEX IF NOT EXISTS idx_event_logs_ts ON event_logs(timestamp DESC);
CREATE INDEX IF NOT EXISTS idx_event_logs_gate ON event_logs(gate_id, timestamp DESC);
CREATE INDEX IF NOT EXISTS idx_routing_rules_gate ON routing_rules(gate_id, priority ASC);
"""


class Database:
    """Async SQLite data access object managing operational configuration and logs."""

    def __init__(self, db_path: str) -> None:
        self.db_path = db_path
        self._conn: Optional[aiosqlite.Connection] = None

    @property
    def conn(self) -> aiosqlite.Connection:
        """Returns the active SQLite connection or raises if `connect()` has not been called."""
        if self._conn is None:
            raise RuntimeError("Database connection is not initialized")
        return self._conn

    async def connect(self, settings: Settings, *, seed_defaults: bool = True) -> None:
        """Opens SQLite in WAL mode, initializes schema/migrations, and optionally seeds defaults."""
        if self.db_path != ":memory:":
            Path(self.db_path).parent.mkdir(parents=True, exist_ok=True)
        self._conn = await aiosqlite.connect(self.db_path)
        self._conn.row_factory = aiosqlite.Row
        await self._conn.execute("PRAGMA journal_mode = WAL;")
        await self._conn.execute("PRAGMA foreign_keys = ON;")
        await self._conn.executescript(SCHEMA_SQL)
        await self._run_migrations()
        await self._conn.commit()
        await self._bootstrap_settings(settings, seed_defaults=seed_defaults)

    async def _run_migrations(self) -> None:
        """Applies non-destructive schema upgrades on existing SQLite databases."""
        async with self.conn.execute("PRAGMA table_info(routing_rules)") as cur:
            cols = {row["name"] for row in await cur.fetchall()}
        if "button_id" not in cols:
            await self.conn.execute(
                "ALTER TABLE routing_rules ADD COLUMN button_id TEXT DEFAULT NULL"
            )

    async def close(self) -> None:
        """Closes the underlying SQLite connection cleanly."""
        if self._conn is not None:
            await self._conn.close()
            self._conn = None

    async def _bootstrap_settings(self, settings: Settings, *, seed_defaults: bool) -> None:
        """Seeds initial system_settings entries and creates default topology on an empty database."""
        defaults = {
            "admin_password_hash": hash_password(settings.admin_initial_password),
            "admin_jwt_secret": settings.admin_jwt_secret or generate_secret_token(32),
            "open_policy": "strict",
            "lease_ttl_sec": "15",
            "ntfy_broker_url": settings.ntfy_broker_url,
            "central_public_url": "",
        }
        for key, val in defaults.items():
            await self.conn.execute(
                "INSERT OR IGNORE INTO system_settings (key, value) VALUES (?, ?)",
                (key, val),
            )
        await self.conn.commit()

        if not seed_defaults:
            return

        async with self.conn.execute("SELECT COUNT(*) AS cnt FROM gates") as cur:
            row = await cur.fetchone()
            gate_count = row["cnt"] if row else 0

        if gate_count == 0:
            await self._seed_initial_topology()

    async def _seed_initial_topology(self) -> None:
        """Creates a sensible out-of-the-box topology (front & rear gates, house & office groups)."""
        now = utc_now_iso()
        for gate_id, name, mb_enabled in (
            ("przod", "Brama przód", 1),
            ("tyl", "Brama tył", 0),
        ):
            raw_secret = generate_secret_token(24)
            await self.conn.execute(
                """
                INSERT INTO gates (
                    id, display_name, secret_hash, ring_timeout_sec, transfer_timeout_sec,
                    auto_hangup_after_open_sec, transfer_fallback_to_caller,
                    mailbox_enabled, mailbox_has_mail, enabled, created_at
                ) VALUES (?, ?, ?, 45, 20, 3.0, 1, ?, 0, 1, ?)
                """,
                (gate_id, name, hash_token(raw_secret), mb_enabled, now),
            )

        cur_dom = await self.conn.execute(
            "INSERT INTO groups (name, description, can_open_without_ring) VALUES (?, ?, 1)",
            ("Domownicy", "Pełny dostęp do wszystkich bram"),
        )
        dom_id = cur_dom.lastrowid

        cur_biuro = await self.conn.execute(
            "INSERT INTO groups (name, description, can_open_without_ring) VALUES (?, ?, 0)",
            ("Biuro", "Obsługa bramy tylnej w godzinach pracy"),
        )
        biuro_id = cur_biuro.lastrowid

        # Przypisanie dostępu do bram (group_gates)
        await self.conn.executemany(
            "INSERT INTO group_gates (group_id, gate_id) VALUES (?, ?)",
            [
                (dom_id, "przod"),
                (dom_id, "tyl"),
                (biuro_id, "tyl"),
            ],
        )

        # Domyślne reguły routingu (7 = polskie święta ustawowe)
        cur_r1 = await self.conn.execute(
            """
            INSERT INTO routing_rules (gate_id, button_id, name, priority, days_json, start_time, end_time, notification_channel, enabled)
            VALUES ('przod', NULL, 'Domownicy cała doba', 10, ?, '00:00', '23:59', 'ring_przod', 1)
            """,
            (json.dumps([0, 1, 2, 3, 4, 5, 6, 7]),),
        )
        await self.conn.execute(
            "INSERT INTO routing_steps (rule_id, step_order, delay_sec, group_id) VALUES (?, 0, 0, ?)",
            (cur_r1.lastrowid, dom_id),
        )

        cur_r2 = await self.conn.execute(
            """
            INSERT INTO routing_rules (gate_id, button_id, name, priority, days_json, start_time, end_time, notification_channel, enabled)
            VALUES ('tyl', NULL, 'Godziny pracy biura (dni robocze)', 10, ?, '08:00', '16:00', 'ring_biznes', 1)
            """,
            (json.dumps([0, 1, 2, 3, 4]),),
        )
        await self.conn.executemany(
            "INSERT INTO routing_steps (rule_id, step_order, delay_sec, group_id) VALUES (?, ?, ?, ?)",
            [
                (cur_r2.lastrowid, 0, 0, biuro_id),
                (cur_r2.lastrowid, 1, 10, dom_id),
            ],
        )

        cur_r3 = await self.conn.execute(
            """
            INSERT INTO routing_rules (gate_id, button_id, name, priority, days_json, start_time, end_time, notification_channel, enabled)
            VALUES ('tyl', NULL, 'Po godzinach pracy, weekendy i święta', 20, ?, '00:00', '23:59', 'ring_tyl', 1)
            """,
            (json.dumps([0, 1, 2, 3, 4, 5, 6, 7]),),
        )
        await self.conn.execute(
            "INSERT INTO routing_steps (rule_id, step_order, delay_sec, group_id) VALUES (?, 0, 0, ?)",
            (cur_r3.lastrowid, dom_id),
        )

        await self.conn.execute(
            "INSERT INTO mailbox_routes (gate_id, group_id) VALUES ('przod', ?)",
            (dom_id,),
        )
        await self.conn.commit()
        logger.info("Initialized default gates ('przod', 'tyl'), groups, and schedules.")

    # =====================================================================
    # System Settings
    # =====================================================================

    async def get_setting(self, key: str, default: str = "") -> str:
        """Fetches a single string value from `system_settings`, falling back to `default`."""
        async with self.conn.execute(
            "SELECT value FROM system_settings WHERE key = ?", (key,)
        ) as cur:
            row = await cur.fetchone()
            return row["value"] if row else default

    async def set_setting(self, key: str, value: str) -> None:
        """Upserts a key/value entry in `system_settings`."""
        await self.conn.execute(
            "INSERT INTO system_settings (key, value) VALUES (?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (key, value),
        )
        await self.conn.commit()

    async def get_public_settings(self) -> Dict[str, Any]:
        """Returns non-secret operational settings safe to expose in the Admin Panel."""
        return {
            "open_policy": await self.get_setting("open_policy", "strict"),
            "lease_ttl_sec": int(await self.get_setting("lease_ttl_sec", "15")),
            "ntfy_broker_url": await self.get_setting("ntfy_broker_url", "http://10.47.34.96:8080"),
            "central_public_url": await self.get_setting("central_public_url", ""),
        }

    # =====================================================================
    # Gates
    # =====================================================================

    async def list_gates(self, *, only_enabled: bool = False) -> List[Dict[str, Any]]:
        """Lists all gates (or only enabled gates) sorted by gate ID."""
        query = "SELECT * FROM gates"
        if only_enabled:
            query += " WHERE enabled = 1"
        query += " ORDER BY id ASC"
        async with self.conn.execute(query) as cur:
            rows = await cur.fetchall()
            return [self._gate_row_to_dict(r) for r in rows]

    async def get_gate(self, gate_id: str) -> Optional[Dict[str, Any]]:
        """Fetches a single gate record by `gate_id`, or `None` if absent."""
        async with self.conn.execute("SELECT * FROM gates WHERE id = ?", (gate_id,)) as cur:
            row = await cur.fetchone()
            return self._gate_row_to_dict(row) if row else None

    async def verify_gate_secret(self, gate_id: str, raw_secret: str) -> Optional[Dict[str, Any]]:
        """Validates an enabled gate's shared secret in constant time and returns its record."""
        async with self.conn.execute("SELECT * FROM gates WHERE id = ?", (gate_id,)) as cur:
            row = await cur.fetchone()
            if not row or not row["enabled"]:
                return None
            if not verify_token_hash(raw_secret, row["secret_hash"]):
                return None
            return self._gate_row_to_dict(row)

    async def create_gate(self, data: Dict[str, Any]) -> TupleGateWithSecret:
        """Creates a new gate with a generated shared secret and returns `(gate_dict, raw_secret)`."""
        raw_secret = generate_secret_token(24)
        now = utc_now_iso()
        await self.conn.execute(
            """
            INSERT INTO gates (
                id, display_name, secret_hash, ring_timeout_sec, transfer_timeout_sec,
                auto_hangup_after_open_sec, transfer_fallback_to_caller,
                mailbox_enabled, mailbox_has_mail, enabled, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 0, ?, ?)
            """,
            (
                data["id"],
                data["display_name"],
                hash_token(raw_secret),
                data["ring_timeout_sec"],
                data["transfer_timeout_sec"],
                data["auto_hangup_after_open_sec"],
                1 if data["transfer_fallback_to_caller"] else 0,
                1 if data["mailbox_enabled"] else 0,
                1 if data["enabled"] else 0,
                now,
            ),
        )
        await self.conn.commit()
        gate = await self.get_gate(data["id"])
        assert gate is not None
        return gate, raw_secret

    async def update_gate(self, gate_id: str, data: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        """Updates mutable configuration fields of an existing gate."""
        cur = await self.conn.execute(
            """
            UPDATE gates SET
                display_name = ?,
                ring_timeout_sec = ?,
                transfer_timeout_sec = ?,
                auto_hangup_after_open_sec = ?,
                transfer_fallback_to_caller = ?,
                mailbox_enabled = ?,
                enabled = ?
            WHERE id = ?
            """,
            (
                data["display_name"],
                data["ring_timeout_sec"],
                data["transfer_timeout_sec"],
                data["auto_hangup_after_open_sec"],
                1 if data["transfer_fallback_to_caller"] else 0,
                1 if data["mailbox_enabled"] else 0,
                1 if data["enabled"] else 0,
                gate_id,
            ),
        )
        await self.conn.commit()
        if cur.rowcount == 0:
            return None
        return await self.get_gate(gate_id)

    async def rotate_gate_secret(self, gate_id: str) -> Optional[str]:
        """Replaces a gate's stored secret hash and returns the new plaintext secret once."""
        raw_secret = generate_secret_token(24)
        cur = await self.conn.execute(
            "UPDATE gates SET secret_hash = ? WHERE id = ?",
            (hash_token(raw_secret), gate_id),
        )
        await self.conn.commit()
        return raw_secret if cur.rowcount > 0 else None

    async def delete_gate(self, gate_id: str) -> bool:
        """Deletes a gate row and cascades deletion to linked tables."""
        cur = await self.conn.execute("DELETE FROM gates WHERE id = ?", (gate_id,))
        await self.conn.commit()
        return cur.rowcount > 0

    async def set_gate_mailbox_state(self, gate_id: str, has_mail: bool) -> Optional[Dict[str, Any]]:
        """Updates a gate's mailbox occupancy flag and UTC update timestamp."""
        now = utc_now_iso()
        cur = await self.conn.execute(
            "UPDATE gates SET mailbox_has_mail = ?, mailbox_updated_at = ? WHERE id = ?",
            (1 if has_mail else 0, now, gate_id),
        )
        await self.conn.commit()
        if cur.rowcount == 0:
            return None
        return await self.get_gate(gate_id)

    @staticmethod
    def _gate_row_to_dict(row: aiosqlite.Row) -> Dict[str, Any]:
        """Converts a raw SQLite gate row into a JSON-ready dictionary without secret hashes."""
        return {
            "id": row["id"],
            "display_name": row["display_name"],
            "ring_timeout_sec": row["ring_timeout_sec"],
            "transfer_timeout_sec": row["transfer_timeout_sec"],
            "auto_hangup_after_open_sec": float(row["auto_hangup_after_open_sec"]),
            "transfer_fallback_to_caller": bool(row["transfer_fallback_to_caller"]),
            "mailbox_enabled": bool(row["mailbox_enabled"]),
            "mailbox_has_mail": bool(row["mailbox_has_mail"]),
            "mailbox_updated_at": row["mailbox_updated_at"],
            "enabled": bool(row["enabled"]),
            "created_at": row["created_at"],
        }

    # =====================================================================
    # Groups & Per-Gate Access (group_gates)
    # =====================================================================

    async def list_groups(self) -> List[Dict[str, Any]]:
        """Lists all user groups along with their assigned `gate_ids`."""
        async with self.conn.execute("SELECT * FROM groups ORDER BY id ASC") as cur:
            groups = [dict(r) for r in await cur.fetchall()]

        for g in groups:
            g["can_open_without_ring"] = bool(g["can_open_without_ring"])
            g["gate_ids"] = await self._get_group_gate_ids(g["id"])
        return groups

    async def get_group(self, group_id: int) -> Optional[Dict[str, Any]]:
        """Fetches a single user group and its accessible gate IDs."""
        async with self.conn.execute("SELECT * FROM groups WHERE id = ?", (group_id,)) as cur:
            row = await cur.fetchone()
            if not row:
                return None
            g = dict(row)
            g["can_open_without_ring"] = bool(g["can_open_without_ring"])
            g["gate_ids"] = await self._get_group_gate_ids(group_id)
            return g

    async def _get_group_gate_ids(self, group_id: int) -> List[str]:
        """Returns sorted gate IDs granted to `group_id` via `group_gates`."""
        async with self.conn.execute(
            "SELECT gate_id FROM group_gates WHERE group_id = ? ORDER BY gate_id ASC",
            (group_id,),
        ) as cur:
            return [r["gate_id"] for r in await cur.fetchall()]

    async def create_group(
        self, name: str, description: str, can_open_without_ring: bool, gate_ids: List[str]
    ) -> Dict[str, Any]:
        """Creates a new user group and attaches its allowed `gate_ids`."""
        cur = await self.conn.execute(
            "INSERT INTO groups (name, description, can_open_without_ring) VALUES (?, ?, ?)",
            (name, description, 1 if can_open_without_ring else 0),
        )
        group_id = cur.lastrowid
        assert group_id is not None
        await self._replace_group_gates(group_id, gate_ids)
        await self.conn.commit()
        grp = await self.get_group(group_id)
        assert grp is not None
        return grp

    async def update_group(
        self,
        group_id: int,
        name: str,
        description: str,
        can_open_without_ring: bool,
        gate_ids: List[str],
    ) -> Optional[Dict[str, Any]]:
        """Updates a group's attributes and replaces its `group_gates` assignments."""
        cur = await self.conn.execute(
            "UPDATE groups SET name = ?, description = ?, can_open_without_ring = ? WHERE id = ?",
            (name, description, 1 if can_open_without_ring else 0, group_id),
        )
        if cur.rowcount == 0:
            return None
        await self._replace_group_gates(group_id, gate_ids)
        await self.conn.commit()
        return await self.get_group(group_id)

    async def _replace_group_gates(self, group_id: int, gate_ids: List[str]) -> None:
        """Replaces all `group_gates` rows for `group_id` with the deduplicated `gate_ids` list."""
        await self.conn.execute("DELETE FROM group_gates WHERE group_id = ?", (group_id,))
        for gid in sorted(set(gate_ids)):
            await self.conn.execute(
                "INSERT INTO group_gates (group_id, gate_id) VALUES (?, ?)",
                (group_id, gid),
            )

    async def delete_group(self, group_id: int) -> bool:
        """Deletes a user group by ID."""
        cur = await self.conn.execute("DELETE FROM groups WHERE id = ?", (group_id,))
        await self.conn.commit()
        return cur.rowcount > 0

    # =====================================================================
    # Devices, Pairing & Gate Authorization Queries
    # =====================================================================

    async def create_pairing_token(
        self, suggested_user_name: str, group_ids: List[int], ttl_minutes: int = 60
    ) -> Dict[str, Any]:
        """Creates an expiring single-use pairing code pre-bound to `group_ids`."""
        code = generate_pairing_code()
        now_dt = datetime.now(timezone.utc).replace(microsecond=0)
        exp_dt = now_dt + timedelta(minutes=ttl_minutes)
        await self.conn.execute(
            """
            INSERT INTO pairing_tokens (code, suggested_user_name, group_ids_json, created_at, expires_at)
            VALUES (?, ?, ?, ?, ?)
            """,
            (
                code,
                suggested_user_name,
                json.dumps(sorted(set(group_ids))),
                now_dt.isoformat(),
                exp_dt.isoformat(),
            ),
        )
        await self.conn.commit()
        return {
            "code": code,
            "suggested_user_name": suggested_user_name,
            "group_ids": sorted(set(group_ids)),
            "created_at": now_dt.isoformat(),
            "expires_at": exp_dt.isoformat(),
            "used_at": None,
        }

    async def list_pairing_tokens(self) -> List[Dict[str, Any]]:
        """Returns up to 50 most recent pairing tokens ordered newest first."""
        async with self.conn.execute(
            "SELECT * FROM pairing_tokens ORDER BY created_at DESC LIMIT 50"
        ) as cur:
            rows = await cur.fetchall()
            return [
                {
                    "code": r["code"],
                    "suggested_user_name": r["suggested_user_name"],
                    "group_ids": json.loads(r["group_ids_json"]),
                    "created_at": r["created_at"],
                    "expires_at": r["expires_at"],
                    "used_at": r["used_at"],
                    "used_by_device_id": r["used_by_device_id"],
                }
                for r in rows
            ]

    async def delete_pairing_token(self, code: str) -> bool:
        """Deletes a pairing token by its code."""
        cur = await self.conn.execute("DELETE FROM pairing_tokens WHERE code = ?", (code,))
        await self.conn.commit()
        return cur.rowcount > 0

    async def register_device_with_pairing_code(
        self, pairing_code: str, up_endpoint: str, user_name_override: Optional[str] = None
    ) -> Optional[TupleDeviceWithToken]:
        """Consumes a valid pairing token, creates a mobile device record, and returns `(device, auth_token)`."""
        norm_code = normalize_pairing_code(pairing_code)
        async with self.conn.execute(
            "SELECT * FROM pairing_tokens WHERE code = ?", (norm_code,)
        ) as cur:
            token_row = await cur.fetchone()

        if not token_row or token_row["used_at"] is not None:
            return None

        expires_at = datetime.fromisoformat(token_row["expires_at"])
        if datetime.now(timezone.utc) > expires_at:
            return None

        device_id = str(uuid.uuid4())
        raw_auth_token = generate_secret_token(32)
        now = utc_now_iso()
        final_name = (user_name_override or "").strip() or token_row["suggested_user_name"]
        group_ids: List[int] = json.loads(token_row["group_ids_json"])

        await self.conn.execute(
            """
            INSERT INTO devices (id, user_name, up_endpoint, auth_token_hash, enabled, created_at, last_seen_at)
            VALUES (?, ?, ?, ?, 1, ?, ?)
            """,
            (device_id, final_name, up_endpoint.strip(), hash_token(raw_auth_token), now, now),
        )
        for gid in group_ids:
            await self.conn.execute(
                "INSERT OR IGNORE INTO device_groups (device_id, group_id) VALUES (?, ?)",
                (device_id, gid),
            )
        await self.conn.execute(
            "UPDATE pairing_tokens SET used_at = ?, used_by_device_id = ? WHERE code = ?",
            (now, device_id, norm_code),
        )
        await self.conn.commit()

        device = await self.get_device_with_permissions(device_id)
        assert device is not None
        return device, raw_auth_token

    async def authenticate_device(self, raw_auth_token: str) -> Optional[Dict[str, Any]]:
        """Authenticates an enabled mobile device by Bearer token, refreshing its `last_seen_at`."""
        token_h = hash_token(raw_auth_token)
        async with self.conn.execute(
            "SELECT id, enabled FROM devices WHERE auth_token_hash = ?", (token_h,)
        ) as cur:
            row = await cur.fetchone()
            if not row or not row["enabled"]:
                return None
            device_id = row["id"]

        await self.conn.execute(
            "UPDATE devices SET last_seen_at = ? WHERE id = ?",
            (utc_now_iso(), device_id),
        )
        await self.conn.commit()
        return await self.get_device_with_permissions(device_id)

    async def get_device_with_permissions(self, device_id: str) -> Optional[Dict[str, Any]]:
        """Loads a device profile along with resolved group memberships and effective per-gate permissions."""
        async with self.conn.execute("SELECT * FROM devices WHERE id = ?", (device_id,)) as cur:
            dev_row = await cur.fetchone()
            if not dev_row:
                return None

        async with self.conn.execute(
            """
            SELECT g.id, g.name, g.can_open_without_ring
            FROM groups g
            JOIN device_groups dg ON dg.group_id = g.id
            WHERE dg.device_id = ?
            ORDER BY g.id ASC
            """,
            (device_id,),
        ) as cur:
            groups = [
                {
                    "id": r["id"],
                    "name": r["name"],
                    "can_open_without_ring": bool(r["can_open_without_ring"]),
                }
                for r in await cur.fetchall()
            ]

        async with self.conn.execute(
            """
            SELECT DISTINCT gg.gate_id, g.can_open_without_ring
            FROM device_groups dg
            JOIN groups g ON g.id = dg.group_id
            JOIN group_gates gg ON gg.group_id = g.id
            JOIN gates gt ON gt.id = gg.gate_id
            WHERE dg.device_id = ? AND gt.enabled = 1
            ORDER BY gg.gate_id ASC
            """,
            (device_id,),
        ) as cur:
            rows = await cur.fetchall()

        accessible_gates: Set[str] = set()
        open_without_ring_gates: Set[str] = set()
        for r in rows:
            accessible_gates.add(r["gate_id"])
            if r["can_open_without_ring"]:
                open_without_ring_gates.add(r["gate_id"])

        return {
            "device_id": dev_row["id"],
            "user_name": dev_row["user_name"],
            "up_endpoint": dev_row["up_endpoint"],
            "enabled": bool(dev_row["enabled"]),
            "created_at": dev_row["created_at"],
            "last_seen_at": dev_row["last_seen_at"],
            "groups": groups,
            "group_ids": [g["id"] for g in groups],
            "accessible_gate_ids": sorted(accessible_gates),
            "open_without_ring_gate_ids": sorted(open_without_ring_gates),
        }

    async def list_devices(self) -> List[Dict[str, Any]]:
        """Returns all paired mobile devices enriched with group and gate permission summaries."""
        async with self.conn.execute("SELECT id FROM devices ORDER BY created_at DESC") as cur:
            ids = [r["id"] for r in await cur.fetchall()]
        result = []
        for did in ids:
            dev = await self.get_device_with_permissions(did)
            if dev:
                result.append(dev)
        return result

    async def update_device_endpoint(self, device_id: str, up_endpoint: str) -> None:
        """Updates a mobile device's UnifiedPush NTFY callback endpoint URL."""
        await self.conn.execute(
            "UPDATE devices SET up_endpoint = ?, last_seen_at = ? WHERE id = ?",
            (up_endpoint.strip(), utc_now_iso(), device_id),
        )
        await self.conn.commit()

    async def update_device_admin(
        self, device_id: str, user_name: str, enabled: bool, group_ids: List[int]
    ) -> Optional[Dict[str, Any]]:
        """Updates a device's user name, enabled status, and group memberships from the Admin Panel."""
        cur = await self.conn.execute(
            "UPDATE devices SET user_name = ?, enabled = ? WHERE id = ?",
            (user_name, 1 if enabled else 0, device_id),
        )
        if cur.rowcount == 0:
            return None
        await self.conn.execute("DELETE FROM device_groups WHERE device_id = ?", (device_id,))
        for gid in sorted(set(group_ids)):
            await self.conn.execute(
                "INSERT INTO device_groups (device_id, group_id) VALUES (?, ?)",
                (device_id, gid),
            )
        await self.conn.commit()
        return await self.get_device_with_permissions(device_id)

    async def delete_device(self, device_id: str) -> bool:
        """Permanently deletes a paired mobile device."""
        cur = await self.conn.execute("DELETE FROM devices WHERE id = ?", (device_id,))
        await self.conn.commit()
        return cur.rowcount > 0

    async def get_devices_for_group_and_gate(
        self, group_id: int, gate_id: str
    ) -> List[Dict[str, Any]]:
        """
        Returns enabled devices belonging to `group_id` ONLY IF those devices
        also have access to `gate_id` via `group_gates`.
        """
        async with self.conn.execute(
            """
            SELECT DISTINCT d.id, d.user_name, d.up_endpoint
            FROM devices d
            JOIN device_groups dg_target ON dg_target.device_id = d.id AND dg_target.group_id = ?
            JOIN device_groups dg_acc ON dg_acc.device_id = d.id
            JOIN group_gates gg ON gg.group_id = dg_acc.group_id AND gg.gate_id = ?
            WHERE d.enabled = 1
            ORDER BY d.id ASC
            """,
            (group_id, gate_id),
        ) as cur:
            return [dict(r) for r in await cur.fetchall()]

    async def get_all_devices_with_gate_access(self, gate_id: str) -> List[Dict[str, Any]]:
        """Fallback: all enabled devices whose groups grant access to `gate_id`."""
        async with self.conn.execute(
            """
            SELECT DISTINCT d.id, d.user_name, d.up_endpoint
            FROM devices d
            JOIN device_groups dg ON dg.device_id = d.id
            JOIN group_gates gg ON gg.group_id = dg.group_id AND gg.gate_id = ?
            WHERE d.enabled = 1
            ORDER BY d.id ASC
            """,
            (gate_id,),
        ) as cur:
            return [dict(r) for r in await cur.fetchall()]

    # =====================================================================
    # Gate Buttons (Multi-Button Intercom Recipients per Gate)
    # =====================================================================

    async def list_gate_buttons(self, gate_id: Optional[str] = None) -> List[Dict[str, Any]]:
        """Lists multi-button intercom targets (optionally scoped to one gate) with assigned groups."""
        if gate_id:
            cur = await self.conn.execute(
                "SELECT * FROM gate_buttons WHERE gate_id = ? ORDER BY button_id ASC",
                (gate_id,),
            )
        else:
            cur = await self.conn.execute(
                "SELECT * FROM gate_buttons ORDER BY gate_id ASC, button_id ASC"
            )
        rows = await cur.fetchall()
        await cur.close()

        out: List[Dict[str, Any]] = []
        for r in rows:
            groups = await self._list_gate_button_groups(r["gate_id"], r["button_id"])
            out.append(
                {
                    "gate_id": r["gate_id"],
                    "button_id": r["button_id"],
                    "display_name": r["display_name"],
                    "serial_code_hint": r["serial_code_hint"],
                    "group_ids": [g["id"] for g in groups],
                    "groups": groups,
                }
            )
        return out

    async def get_gate_button(self, gate_id: str, button_id: str) -> Optional[Dict[str, Any]]:
        """Fetches a single multi-button definition and its assigned recipient groups."""
        async with self.conn.execute(
            "SELECT * FROM gate_buttons WHERE gate_id = ? AND button_id = ?",
            (gate_id, button_id),
        ) as cur:
            row = await cur.fetchone()
            if not row:
                return None
        groups = await self._list_gate_button_groups(gate_id, button_id)
        return {
            "gate_id": row["gate_id"],
            "button_id": row["button_id"],
            "display_name": row["display_name"],
            "serial_code_hint": row["serial_code_hint"],
            "group_ids": [g["id"] for g in groups],
            "groups": groups,
        }

    async def _list_gate_button_groups(
        self, gate_id: str, button_id: str
    ) -> List[Dict[str, Any]]:
        """Returns group summaries assigned to a specific `(gate_id, button_id)` target."""
        async with self.conn.execute(
            """
            SELECT g.id, g.name
            FROM gate_button_groups gbg
            JOIN groups g ON g.id = gbg.group_id
            WHERE gbg.gate_id = ? AND gbg.button_id = ?
            ORDER BY g.id ASC
            """,
            (gate_id, button_id),
        ) as cur:
            return [dict(r) for r in await cur.fetchall()]

    async def upsert_gate_button(
        self,
        gate_id: str,
        button_id: str,
        display_name: str,
        serial_code_hint: str,
        group_ids: List[int],
    ) -> Dict[str, Any]:
        """Creates or updates a gate button target and replaces its assigned recipient groups."""
        await self.conn.execute(
            """
            INSERT INTO gate_buttons (gate_id, button_id, display_name, serial_code_hint)
            VALUES (?, ?, ?, ?)
            ON CONFLICT(gate_id, button_id) DO UPDATE SET
                display_name = excluded.display_name,
                serial_code_hint = excluded.serial_code_hint
            """,
            (gate_id, button_id, display_name, serial_code_hint),
        )
        await self.conn.execute(
            "DELETE FROM gate_button_groups WHERE gate_id = ? AND button_id = ?",
            (gate_id, button_id),
        )
        for gid in sorted(set(group_ids)):
            await self.conn.execute(
                "INSERT INTO gate_button_groups (gate_id, button_id, group_id) VALUES (?, ?, ?)",
                (gate_id, button_id, gid),
            )
        await self.conn.commit()
        btn = await self.get_gate_button(gate_id, button_id)
        assert btn is not None
        return btn

    async def delete_gate_button(self, gate_id: str, button_id: str) -> bool:
        """Deletes a gate button target and any routing rules specifically targeting it."""
        cur = await self.conn.execute(
            "DELETE FROM gate_buttons WHERE gate_id = ? AND button_id = ?",
            (gate_id, button_id),
        )
        await self.conn.execute(
            "DELETE FROM routing_rules WHERE gate_id = ? AND button_id = ?",
            (gate_id, button_id),
        )
        await self.conn.commit()
        return cur.rowcount > 0

    # =====================================================================
    # Routing Rules, Steps & Mailbox Routes
    # =====================================================================

    async def list_routing_rules(self, gate_id: Optional[str] = None) -> List[Dict[str, Any]]:
        """Lists schedule routing rules with their ordered cascade steps."""
        if gate_id:
            cur = await self.conn.execute(
                "SELECT * FROM routing_rules WHERE gate_id = ? ORDER BY priority ASC, id ASC",
                (gate_id,),
            )
        else:
            cur = await self.conn.execute(
                "SELECT * FROM routing_rules ORDER BY gate_id ASC, priority ASC, id ASC"
            )
        rules_raw = await cur.fetchall()
        await cur.close()

        result = []
        for r in rules_raw:
            steps = await self._list_steps_for_rule(r["id"])
            result.append(
                {
                    "id": r["id"],
                    "gate_id": r["gate_id"],
                    "button_id": r["button_id"],
                    "name": r["name"],
                    "priority": r["priority"],
                    "days_of_week": json.loads(r["days_json"]),
                    "start_time": r["start_time"],
                    "end_time": r["end_time"],
                    "notification_channel": r["notification_channel"],
                    "enabled": bool(r["enabled"]),
                    "steps": steps,
                }
            )
        return result

    async def _list_steps_for_rule(self, rule_id: int) -> List[Dict[str, Any]]:
        """Loads ordered cascade escalation steps for a single routing rule."""
        async with self.conn.execute(
            """
            SELECT rs.step_order, rs.delay_sec, rs.group_id, g.name AS group_name
            FROM routing_steps rs
            JOIN groups g ON g.id = rs.group_id
            WHERE rs.rule_id = ?
            ORDER BY rs.step_order ASC
            """,
            (rule_id,),
        ) as cur:
            return [dict(r) for r in await cur.fetchall()]

    async def create_routing_rule(self, data: Dict[str, Any]) -> Dict[str, Any]:
        """Inserts a new schedule routing rule along with its cascade escalation steps."""
        btn_id = (data.get("button_id") or "").strip() or None
        if btn_id == "all":
            btn_id = None
        cur = await self.conn.execute(
            """
            INSERT INTO routing_rules (
                gate_id, button_id, name, priority, days_json, start_time, end_time, notification_channel, enabled
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                data["gate_id"],
                btn_id,
                data["name"],
                data["priority"],
                json.dumps(data["days_of_week"]),
                data["start_time"],
                data["end_time"],
                data["notification_channel"],
                1 if data["enabled"] else 0,
            ),
        )
        rule_id = cur.lastrowid
        assert rule_id is not None
        await self._replace_rule_steps(rule_id, data["steps"])
        await self.conn.commit()
        rules = [r for r in await self.list_routing_rules(data["gate_id"]) if r["id"] == rule_id]
        return rules[0]

    async def update_routing_rule(
        self, rule_id: int, data: Dict[str, Any]
    ) -> Optional[Dict[str, Any]]:
        """Updates a schedule routing rule and replaces its cascade steps."""
        btn_id = (data.get("button_id") or "").strip() or None
        if btn_id == "all":
            btn_id = None
        cur = await self.conn.execute(
            """
            UPDATE routing_rules SET
                gate_id = ?, button_id = ?, name = ?, priority = ?, days_json = ?,
                start_time = ?, end_time = ?, notification_channel = ?, enabled = ?
            WHERE id = ?
            """,
            (
                data["gate_id"],
                btn_id,
                data["name"],
                data["priority"],
                json.dumps(data["days_of_week"]),
                data["start_time"],
                data["end_time"],
                data["notification_channel"],
                1 if data["enabled"] else 0,
                rule_id,
            ),
        )
        if cur.rowcount == 0:
            return None
        await self._replace_rule_steps(rule_id, data["steps"])
        await self.conn.commit()
        rules = [r for r in await self.list_routing_rules(data["gate_id"]) if r["id"] == rule_id]
        return rules[0] if rules else None

    async def _replace_rule_steps(self, rule_id: int, steps: List[Dict[str, Any]]) -> None:
        """Replaces all cascade `routing_steps` for `rule_id` in order."""
        await self.conn.execute("DELETE FROM routing_steps WHERE rule_id = ?", (rule_id,))
        for idx, step in enumerate(steps):
            await self.conn.execute(
                "INSERT INTO routing_steps (rule_id, step_order, delay_sec, group_id) VALUES (?, ?, ?, ?)",
                (rule_id, idx, step["delay_sec"], step["group_id"]),
            )

    async def delete_routing_rule(self, rule_id: int) -> bool:
        """Deletes a routing rule and its cascaded steps."""
        cur = await self.conn.execute("DELETE FROM routing_rules WHERE id = ?", (rule_id,))
        await self.conn.commit()
        return cur.rowcount > 0

    async def get_mailbox_route_groups(self, gate_id: str) -> List[int]:
        """Returns sorted group IDs configured to receive mailbox notifications for `gate_id`."""
        async with self.conn.execute(
            "SELECT group_id FROM mailbox_routes WHERE gate_id = ? ORDER BY group_id ASC",
            (gate_id,),
        ) as cur:
            return [r["group_id"] for r in await cur.fetchall()]

    async def set_mailbox_route_groups(self, gate_id: str, group_ids: List[int]) -> List[int]:
        """Replaces the mailbox notification recipient groups for `gate_id`."""
        await self.conn.execute("DELETE FROM mailbox_routes WHERE gate_id = ?", (gate_id,))
        for gid in sorted(set(group_ids)):
            await self.conn.execute(
                "INSERT INTO mailbox_routes (gate_id, group_id) VALUES (?, ?)",
                (gate_id, gid),
            )
        await self.conn.commit()
        return await self.get_mailbox_route_groups(gate_id)

    async def get_mailbox_target_devices(self, gate_id: str) -> List[Dict[str, Any]]:
        """Resolves unique enabled devices that should receive mailbox alerts for `gate_id`."""
        group_ids = await self.get_mailbox_route_groups(gate_id)
        if not group_ids:
            return await self.get_all_devices_with_gate_access(gate_id)
        seen: Dict[str, Dict[str, Any]] = {}
        for gid in group_ids:
            for dev in await self.get_devices_for_group_and_gate(gid, gate_id):
                seen[dev["id"]] = dev
        return list(seen.values())

    # =====================================================================
    # Event Logs & Backup Export/Import
    # =====================================================================

    async def log_event(
        self,
        event_type: str,
        *,
        gate_id: Optional[str] = None,
        call_id: Optional[str] = None,
        actor_device_id: Optional[str] = None,
        actor_name: Optional[str] = None,
        details: Optional[Dict[str, Any]] = None,
    ) -> None:
        """Appends a UTC-timestamped audit record to `event_logs`."""
        await self.conn.execute(
            """
            INSERT INTO event_logs (timestamp, gate_id, call_id, event_type, actor_device_id, actor_name, details_json)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                utc_now_iso(),
                gate_id,
                call_id,
                event_type,
                actor_device_id,
                actor_name,
                json.dumps(details or {}, ensure_ascii=False),
            ),
        )
        await self.conn.commit()

    async def list_event_logs(
        self,
        *,
        gate_id: Optional[str] = None,
        event_type: Optional[str] = None,
        limit: int = 100,
    ) -> List[Dict[str, Any]]:
        """Queries audit logs in reverse chronological order with optional gate/event filters."""
        clauses = []
        params: List[Any] = []
        if gate_id:
            clauses.append("gate_id = ?")
            params.append(gate_id)
        if event_type:
            clauses.append("event_type = ?")
            params.append(event_type)

        where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        params.append(min(max(1, limit), 500))
        async with self.conn.execute(
            f"SELECT * FROM event_logs {where_sql} ORDER BY id DESC LIMIT ?",
            params,
        ) as cur:
            rows = await cur.fetchall()
            return [
                {
                    "id": r["id"],
                    "timestamp": r["timestamp"],
                    "gate_id": r["gate_id"],
                    "call_id": r["call_id"],
                    "event_type": r["event_type"],
                    "actor_device_id": r["actor_device_id"],
                    "actor_name": r["actor_name"],
                    "details": json.loads(r["details_json"]),
                }
                for r in rows
            ]

    async def export_backup(self) -> Dict[str, Any]:
        """Serializes settings, gates, multi-buttons, groups, schedules, and mailbox routes to JSON."""
        gates = await self.list_gates()
        groups = await self.list_groups()
        buttons = await self.list_gate_buttons()
        rules = await self.list_routing_rules()
        mailbox_map = {g["id"]: await self.get_mailbox_route_groups(g["id"]) for g in gates}
        public_settings = await self.get_public_settings()
        return {
            "version": 2,
            "exported_at": utc_now_iso(),
            "settings": public_settings,
            "gates": gates,
            "groups": groups,
            "gate_buttons": buttons,
            "routing_rules": rules,
            "mailbox_routes": mailbox_map,
        }

    async def import_backup(self, payload: Dict[str, Any]) -> None:
        """Restores settings, gates, groups, buttons, schedules, and mailbox routes from a JSON backup."""
        settings_part = payload.get("settings") or {}
        for k in ("open_policy", "lease_ttl_sec", "ntfy_broker_url", "central_public_url"):
            if k in settings_part and settings_part[k] is not None:
                await self.set_setting(k, str(settings_part[k]))

        for g in payload.get("gates") or []:
            existing = await self.get_gate(g["id"])
            if existing:
                await self.update_gate(g["id"], g)
            else:
                await self.create_gate(g)

        group_name_to_id: Dict[str, int] = {}
        existing_groups = {grp["name"]: grp["id"] for grp in await self.list_groups()}
        old_id_to_new_id: Dict[int, int] = {}

        for grp in payload.get("groups") or []:
            name = grp["name"]
            gate_ids = grp.get("gate_ids") or []
            if name in existing_groups:
                gid = existing_groups[name]
                await self.update_group(
                    gid, name, grp.get("description", ""), bool(grp.get("can_open_without_ring")), gate_ids
                )
            else:
                created = await self.create_group(
                    name, grp.get("description", ""), bool(grp.get("can_open_without_ring")), gate_ids
                )
                gid = created["id"]
            group_name_to_id[name] = gid
            if "id" in grp:
                old_id_to_new_id[int(grp["id"])] = gid

        for btn in payload.get("gate_buttons") or []:
            if await self.get_gate(btn["gate_id"]):
                mapped_gids = [
                    old_id_to_new_id[int(og)]
                    for og in (btn.get("group_ids") or [])
                    if int(og) in old_id_to_new_id
                ]
                await self.upsert_gate_button(
                    btn["gate_id"],
                    btn["button_id"],
                    btn.get("display_name", btn["button_id"]),
                    btn.get("serial_code_hint", ""),
                    mapped_gids,
                )

        if "routing_rules" in payload and isinstance(payload["routing_rules"], list):
            await self.conn.execute("DELETE FROM routing_rules")
            await self.conn.commit()
            for rule in payload["routing_rules"]:
                mapped_steps = []
                for step in rule.get("steps") or []:
                    target_gid = old_id_to_new_id.get(int(step["group_id"]))
                    if target_gid is None and step.get("group_name") in group_name_to_id:
                        target_gid = group_name_to_id[step["group_name"]]
                    if target_gid is not None:
                        mapped_steps.append({"delay_sec": int(step["delay_sec"]), "group_id": target_gid})
                if mapped_steps:
                    await self.create_routing_rule({**rule, "steps": mapped_steps})

        if "mailbox_routes" in payload and isinstance(payload["mailbox_routes"], dict):
            for gate_id, old_gids in payload["mailbox_routes"].items():
                if await self.get_gate(gate_id):
                    mapped_gids = [
                        old_id_to_new_id[int(og)] for og in old_gids if int(og) in old_id_to_new_id
                    ]
                    await self.set_mailbox_route_groups(gate_id, mapped_gids)


TupleGateWithSecret = tuple[Dict[str, Any], str]
TupleDeviceWithToken = tuple[Dict[str, Any], str]
