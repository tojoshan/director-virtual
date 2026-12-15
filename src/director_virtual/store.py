"""Persistencia local en SQLite (PRD v0.3 secciones 6, 8, 9, 10, 15 y AC-06/07/08/14).

Usa `sqlite3` nativo de Python (cero servicios externos, cero Docker/WSL).
Soporta proyectos, biblias versionadas, historial de versiones de tomas,
proteccion de tomas bloqueadas (`locked`), marcado de obsolescencia (`stale`)
al editar el texto fuente, y copias de seguridad en un solo archivo JSON.
"""

from __future__ import annotations

import json
import sqlite3
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from director_virtual import SCHEMA_VERSION
from director_virtual.schemas import BeatOutput, ContinuityBible, DirectorPreferences, Shot, ShotStatus


def _utcnow() -> str:
    return datetime.now(timezone.utc).isoformat()


@dataclass
class ProposalRecord:
    proposal_id: str
    project_id: str
    style: str
    label: str
    is_active: bool
    bibles: list[ContinuityBible]
    beats: list[BeatOutput]
    created_at: str


@dataclass
class ProjectRecord:
    project_id: str
    name: str
    source_text: str
    aspect_ratio: str
    visual_tone: str
    era: str
    prompt_language: str
    target_duration_seconds: float | None
    clip_duration_min: float
    clip_duration_limit: float
    created_at: str
    updated_at: str
    preferences_json: str = "{}"

    def preferences(self) -> DirectorPreferences:
        try:
            return DirectorPreferences.model_validate_json(self.preferences_json or "{}")
        except Exception:
            return DirectorPreferences()


class ProjectStore:
    """Almacen local SQLite para proyectos, biblias, beats y versiones de tomas."""

    def __init__(self, db_path: Path | str = Path("director_virtual.db")) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_schema()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON;")
        return conn

    def _init_schema(self) -> None:
        with self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS projects (
                    project_id TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    source_text TEXT NOT NULL,
                    aspect_ratio TEXT NOT NULL DEFAULT '16:9',
                    visual_tone TEXT NOT NULL DEFAULT '',
                    era TEXT NOT NULL DEFAULT '',
                    prompt_language TEXT NOT NULL DEFAULT 'en',
                    target_duration_seconds REAL,
                    clip_duration_min REAL NOT NULL DEFAULT 4.0,
                    clip_duration_limit REAL NOT NULL DEFAULT 14.0,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS bibles (
                    project_id TEXT NOT NULL,
                    bible_id TEXT NOT NULL,
                    scene_id TEXT NOT NULL,
                    version INTEGER NOT NULL,
                    payload_json TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    PRIMARY KEY (project_id, bible_id, version),
                    FOREIGN KEY (project_id) REFERENCES projects(project_id) ON DELETE CASCADE
                );

                CREATE TABLE IF NOT EXISTS beats (
                    project_id TEXT NOT NULL,
                    scene_id TEXT NOT NULL,
                    beat_id TEXT NOT NULL,
                    source_span_start INTEGER NOT NULL,
                    source_span_end INTEGER NOT NULL,
                    source_text TEXT NOT NULL,
                    dramatic_intent TEXT NOT NULL,
                    bible_id TEXT NOT NULL,
                    bible_version INTEGER NOT NULL,
                    open_assumptions_json TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    PRIMARY KEY (project_id, beat_id),
                    FOREIGN KEY (project_id) REFERENCES projects(project_id) ON DELETE CASCADE
                );

                CREATE TABLE IF NOT EXISTS shots (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    project_id TEXT NOT NULL,
                    scene_id TEXT NOT NULL,
                    beat_id TEXT NOT NULL,
                    shot_id TEXT NOT NULL,
                    version INTEGER NOT NULL,
                    is_current INTEGER NOT NULL DEFAULT 1,
                    status TEXT NOT NULL,
                    order_idx INTEGER NOT NULL,
                    payload_json TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    UNIQUE (project_id, shot_id, version),
                    FOREIGN KEY (project_id) REFERENCES projects(project_id) ON DELETE CASCADE
                );

                CREATE INDEX IF NOT EXISTS idx_shots_current
                    ON shots(project_id, beat_id, is_current, order_idx);

                CREATE TABLE IF NOT EXISTS proposals (
                    proposal_id TEXT PRIMARY KEY,
                    project_id TEXT NOT NULL,
                    style TEXT NOT NULL,
                    label TEXT NOT NULL,
                    is_active INTEGER NOT NULL DEFAULT 0,
                    bibles_json TEXT NOT NULL,
                    beats_json TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    FOREIGN KEY (project_id) REFERENCES projects(project_id) ON DELETE CASCADE
                );

                CREATE TABLE IF NOT EXISTS wan2gp_jobs (
                    job_id TEXT PRIMARY KEY,
                    project_id TEXT NOT NULL,
                    shot_id TEXT NOT NULL,
                    shot_version INTEGER,
                    mode TEXT NOT NULL,
                    resolution TEXT NOT NULL,
                    dry_run INTEGER NOT NULL DEFAULT 0,
                    status TEXT NOT NULL,
                    queue_zip_path TEXT NOT NULL,
                    output_dir TEXT NOT NULL,
                    log_path TEXT NOT NULL,
                    result_files_json TEXT NOT NULL DEFAULT '[]',
                    error_message TEXT,
                    created_at TEXT NOT NULL,
                    finished_at TEXT,
                    FOREIGN KEY (project_id) REFERENCES projects(project_id) ON DELETE CASCADE
                );
                """
            )
            # Migracion idempotente para bases creadas en Fase 1 sin preferences_json
            cols = {r["name"] for r in conn.execute("PRAGMA table_info(projects)").fetchall()}
            if "preferences_json" not in cols:
                conn.execute("ALTER TABLE projects ADD COLUMN preferences_json TEXT NOT NULL DEFAULT '{}'")

    # ------------------------------------------------------------------
    # Proyectos
    # ------------------------------------------------------------------

    def create_project(
        self,
        *,
        name: str,
        source_text: str,
        project_id: str | None = None,
        aspect_ratio: str = "16:9",
        visual_tone: str = "",
        era: str = "",
        prompt_language: str = "en",
        target_duration_seconds: float | None = None,
        clip_duration_min: float = 4.0,
        clip_duration_limit: float = 14.0,
    ) -> ProjectRecord:
        pid = project_id or f"proj-{uuid.uuid4().hex[:8]}"
        now = _utcnow()
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO projects (
                    project_id, name, source_text, aspect_ratio, visual_tone, era,
                    prompt_language, target_duration_seconds, clip_duration_min,
                    clip_duration_limit, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    pid,
                    name,
                    source_text,
                    aspect_ratio,
                    visual_tone,
                    era,
                    prompt_language,
                    target_duration_seconds,
                    clip_duration_min,
                    clip_duration_limit,
                    now,
                    now,
                ),
            )
        return self.get_project(pid)

    def get_project(self, project_id: str) -> ProjectRecord:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM projects WHERE project_id = ?", (project_id,)).fetchone()
        if row is None:
            raise KeyError(f"Proyecto no encontrado: {project_id}")
        return ProjectRecord(**dict(row))

    def list_projects(self) -> list[ProjectRecord]:
        with self._connect() as conn:
            rows = conn.execute("SELECT * FROM projects ORDER BY updated_at DESC").fetchall()
        return [ProjectRecord(**dict(r)) for r in rows]

    def update_source_text(self, project_id: str, new_text: str) -> list[str]:
        """Actualiza el texto fuente y marca como `stale` las tomas afectadas sin borrarlas (AC-14)."""
        self.get_project(project_id)  # valida existencia
        now = _utcnow()
        marked_stale: list[str] = []

        with self._connect() as conn:
            conn.execute(
                "UPDATE projects SET source_text = ?, updated_at = ? WHERE project_id = ?",
                (new_text, now, project_id),
            )
            shot_rows = conn.execute(
                """
                SELECT s.id, s.shot_id, s.status, s.payload_json, b.source_text AS beat_text
                FROM shots s
                LEFT JOIN beats b ON b.project_id = s.project_id AND b.beat_id = s.beat_id
                WHERE s.project_id = ? AND s.is_current = 1
                """,
                (project_id,),
            ).fetchall()

            for row in shot_rows:
                shot = Shot.model_validate_json(row["payload_json"])
                affected = False
                if shot.source_span is not None:
                    span_slice = new_text[shot.source_span.start : shot.source_span.end]
                    beat_text = row["beat_text"] or ""
                    if beat_text and span_slice != beat_text:
                        affected = True
                    elif shot.source_span.end > len(new_text):
                        affected = True
                else:
                    # Toma inventada: si el texto del beat cambio en el nuevo texto, tambien queda stale
                    beat_text = row["beat_text"] or ""
                    if beat_text and beat_text not in new_text:
                        affected = True

                if affected and shot.status != ShotStatus.STALE:
                    shot.status = ShotStatus.STALE
                    conn.execute(
                        "UPDATE shots SET status = ?, payload_json = ? WHERE id = ?",
                        (shot.status.value, shot.model_dump_json(), row["id"]),
                    )
                    marked_stale.append(shot.shot_id)

        return marked_stale

    # ------------------------------------------------------------------
    # Biblias, Beats y Tomas (con proteccion de `locked` y versionado)
    # ------------------------------------------------------------------

    def save_bible(self, project_id: str, bible: ContinuityBible) -> ContinuityBible:
        now = _utcnow()
        with self._connect() as conn:
            existing = conn.execute(
                "SELECT MAX(version) AS max_v FROM bibles WHERE project_id = ? AND bible_id = ?",
                (project_id, bible.id),
            ).fetchone()
            next_v = (existing["max_v"] or 0) + 1 if existing and existing["max_v"] is not None else bible.version
            stored = bible.model_copy(deep=True)
            stored.version = max(next_v, bible.version)
            conn.execute(
                """
                INSERT INTO bibles (project_id, bible_id, scene_id, version, payload_json, created_at)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (project_id, stored.id, stored.scene_id, stored.version, stored.model_dump_json(), now),
            )
            conn.execute("UPDATE projects SET updated_at = ? WHERE project_id = ?", (now, project_id))
        return stored

    def update_bible_and_mark_stale(
        self,
        project_id: str,
        updated_bible: ContinuityBible,
    ) -> tuple[ContinuityBible, list[str], list[str]]:
        """Guarda nueva version de biblia y marca `stale` las tomas afectadas sin romper `locked` (Fase 3)."""
        self.get_project(project_id)
        saved_bible = self.save_bible(project_id, updated_bible)
        marked_stale: list[str] = []
        locked_conflicts: list[str] = []
        now = _utcnow()

        with self._connect() as conn:
            conn.execute(
                "UPDATE beats SET bible_version = ?, updated_at = ? WHERE project_id = ? AND scene_id = ?",
                (saved_bible.version, now, project_id, saved_bible.scene_id),
            )
            shot_rows = conn.execute(
                """
                SELECT id, shot_id, status, payload_json
                FROM shots
                WHERE project_id = ? AND scene_id = ? AND is_current = 1
                """,
                (project_id, saved_bible.scene_id),
            ).fetchall()

            for row in shot_rows:
                shot = Shot.model_validate_json(row["payload_json"])
                if shot.bible_version_compiled >= saved_bible.version:
                    continue
                if shot.status == ShotStatus.LOCKED:
                    locked_conflicts.append(shot.shot_id)
                    continue
                if shot.status != ShotStatus.STALE:
                    shot.status = ShotStatus.STALE
                    conn.execute(
                        "UPDATE shots SET status = ?, payload_json = ? WHERE id = ?",
                        (shot.status.value, shot.model_dump_json(), row["id"]),
                    )
                marked_stale.append(shot.shot_id)

        return saved_bible, marked_stale, locked_conflicts

    def get_latest_bibles(self, project_id: str) -> list[ContinuityBible]:
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT b.payload_json
                FROM bibles b
                INNER JOIN (
                    SELECT bible_id, MAX(version) AS max_v
                    FROM bibles
                    WHERE project_id = ?
                    GROUP BY bible_id
                ) latest ON b.bible_id = latest.bible_id AND b.version = latest.max_v
                WHERE b.project_id = ?
                ORDER BY b.scene_id ASC
                """,
                (project_id, project_id),
            ).fetchall()
        return [ContinuityBible.model_validate_json(r["payload_json"]) for r in rows]

    def save_beat_result(self, project_id: str, beat: BeatOutput) -> list[Shot]:
        """Persiste un beat y sus tomas, respetando siempre las tomas `locked` existentes (AC-08)."""
        now = _utcnow()
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO beats (
                    project_id, scene_id, beat_id, source_span_start, source_span_end,
                    source_text, dramatic_intent, bible_id, bible_version,
                    open_assumptions_json, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(project_id, beat_id) DO UPDATE SET
                    scene_id = excluded.scene_id,
                    source_span_start = excluded.source_span_start,
                    source_span_end = excluded.source_span_end,
                    source_text = excluded.source_text,
                    dramatic_intent = excluded.dramatic_intent,
                    bible_id = excluded.bible_id,
                    bible_version = excluded.bible_version,
                    open_assumptions_json = excluded.open_assumptions_json,
                    updated_at = excluded.updated_at
                """,
                (
                    project_id,
                    beat.scene_id,
                    beat.beat_id,
                    beat.source_span.start,
                    beat.source_span.end,
                    beat.source_text,
                    beat.dramatic_intent,
                    beat.continuity_bible_ref.id,
                    beat.continuity_bible_ref.version,
                    json.dumps(beat.open_assumptions, ensure_ascii=False),
                    now,
                ),
            )

            # Cargar tomas actuales del beat para preservar `locked`
            existing_rows = conn.execute(
                """
                SELECT id, shot_id, version, status, order_idx, payload_json
                FROM shots
                WHERE project_id = ? AND beat_id = ? AND is_current = 1
                ORDER BY order_idx ASC
                """,
                (project_id, beat.beat_id),
            ).fetchall()

            locked_shots: dict[str, Shot] = {}
            max_versions: dict[str, int] = {}
            for r in existing_rows:
                max_versions[r["shot_id"]] = max(max_versions.get(r["shot_id"], 0), r["version"])
                if r["status"] == ShotStatus.LOCKED.value:
                    locked_shots[r["shot_id"]] = Shot.model_validate_json(r["payload_json"])
                else:
                    conn.execute("UPDATE shots SET is_current = 0 WHERE id = ?", (r["id"],))

            # Combinar bloqueadas + nuevas (sin sobreescribir locked)
            final_shots: list[Shot] = list(locked_shots.values())
            for sh in beat.shots:
                if sh.shot_id in locked_shots:
                    continue
                prev_v = max_versions.get(sh.shot_id, 0)
                # Consultar maximo historico global del shot_id por si fue borrado antes
                hist = conn.execute(
                    "SELECT MAX(version) AS mv FROM shots WHERE project_id = ? AND shot_id = ?",
                    (project_id, sh.shot_id),
                ).fetchone()
                hist_v = hist["mv"] if hist and hist["mv"] is not None else 0
                cloned = sh.model_copy(deep=True)
                cloned.version = max(prev_v, hist_v) + 1
                final_shots.append(cloned)

            # Reordenar preservando el orden relativo de las bloqueadas
            final_shots.sort(key=lambda s: (s.order, 0 if s.status == ShotStatus.LOCKED else 1))
            for idx, sh in enumerate(final_shots, start=1):
                sh.order = idx
                if sh.shot_id in locked_shots:
                    conn.execute(
                        """
                        UPDATE shots SET order_idx = ?, payload_json = ?
                        WHERE project_id = ? AND shot_id = ? AND is_current = 1
                        """,
                        (sh.order, sh.model_dump_json(), project_id, sh.shot_id),
                    )
                else:
                    conn.execute(
                        """
                        INSERT INTO shots (
                            project_id, scene_id, beat_id, shot_id, version,
                            is_current, status, order_idx, payload_json, created_at
                        ) VALUES (?, ?, ?, ?, ?, 1, ?, ?, ?, ?)
                        """,
                        (
                            project_id,
                            sh.scene_id,
                            sh.beat_id,
                            sh.shot_id,
                            sh.version,
                            sh.status.value,
                            sh.order,
                            sh.model_dump_json(),
                            now,
                        ),
                    )

            conn.execute("UPDATE projects SET updated_at = ? WHERE project_id = ?", (now, project_id))

        return final_shots

    def get_beats_with_shots(self, project_id: str) -> list[BeatOutput]:
        with self._connect() as conn:
            beat_rows = conn.execute(
                "SELECT * FROM beats WHERE project_id = ? ORDER BY scene_id ASC, beat_id ASC",
                (project_id,),
            ).fetchall()
            out: list[BeatOutput] = []
            for br in beat_rows:
                shot_rows = conn.execute(
                    """
                    SELECT payload_json FROM shots
                    WHERE project_id = ? AND beat_id = ? AND is_current = 1
                    ORDER BY order_idx ASC
                    """,
                    (project_id, br["beat_id"]),
                ).fetchall()
                shots = [Shot.model_validate_json(sr["payload_json"]) for sr in shot_rows]
                out.append(
                    BeatOutput(
                        schema_version=SCHEMA_VERSION,
                        project_id=project_id,
                        scene_id=br["scene_id"],
                        beat_id=br["beat_id"],
                        source_span={"start": br["source_span_start"], "end": br["source_span_end"]},
                        source_text=br["source_text"],
                        dramatic_intent=br["dramatic_intent"],
                        continuity_bible_ref={"id": br["bible_id"], "version": br["bible_version"]},
                        shots=shots,
                        open_assumptions=json.loads(br["open_assumptions_json"]),
                    )
                )
        return out

    def get_shot(self, project_id: str, shot_id: str) -> Shot:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT payload_json FROM shots WHERE project_id = ? AND shot_id = ? AND is_current = 1",
                (project_id, shot_id),
            ).fetchone()
        if row is None:
            raise KeyError(f"Toma no encontrada: {shot_id} en proyecto {project_id}")
        return Shot.model_validate_json(row["payload_json"])

    def get_shot_history(self, project_id: str, shot_id: str) -> list[Shot]:
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT payload_json FROM shots
                WHERE project_id = ? AND shot_id = ?
                ORDER BY version DESC
                """,
                (project_id, shot_id),
            ).fetchall()
        return [Shot.model_validate_json(r["payload_json"]) for r in rows]

    def set_shot_status(self, project_id: str, shot_id: str, status: ShotStatus) -> Shot:
        shot = self.get_shot(project_id, shot_id)
        shot.status = status
        now = _utcnow()
        with self._connect() as conn:
            conn.execute(
                """
                UPDATE shots SET status = ?, payload_json = ?
                WHERE project_id = ? AND shot_id = ? AND is_current = 1
                """,
                (status.value, shot.model_dump_json(), project_id, shot_id),
            )
            conn.execute("UPDATE projects SET updated_at = ? WHERE project_id = ?", (now, project_id))
        return shot

    def save_new_shot_version(self, project_id: str, updated_shot: Shot, *, allow_locked: bool = False) -> Shot:
        """Guarda una nueva version de una toma individual sin alterar el resto de la secuencia (AC-07)."""
        current = self.get_shot(project_id, updated_shot.shot_id)
        if current.status == ShotStatus.LOCKED and not allow_locked:
            raise ValueError(
                f"La toma {updated_shot.shot_id} esta bloqueada (locked). Desbloqueala antes de regenerar o editar."
            )
        now = _utcnow()
        with self._connect() as conn:
            hist = conn.execute(
                "SELECT MAX(version) AS mv FROM shots WHERE project_id = ? AND shot_id = ?",
                (project_id, updated_shot.shot_id),
            ).fetchone()
            next_v = (hist["mv"] or 0) + 1
            cloned = updated_shot.model_copy(deep=True)
            cloned.version = next_v
            conn.execute(
                "UPDATE shots SET is_current = 0 WHERE project_id = ? AND shot_id = ? AND is_current = 1",
                (project_id, updated_shot.shot_id),
            )
            conn.execute(
                """
                INSERT INTO shots (
                    project_id, scene_id, beat_id, shot_id, version,
                    is_current, status, order_idx, payload_json, created_at
                ) VALUES (?, ?, ?, ?, ?, 1, ?, ?, ?, ?)
                """,
                (
                    project_id,
                    cloned.scene_id,
                    cloned.beat_id,
                    cloned.shot_id,
                    cloned.version,
                    cloned.status.value,
                    cloned.order,
                    cloned.model_dump_json(),
                    now,
                ),
            )
            conn.execute("UPDATE projects SET updated_at = ? WHERE project_id = ?", (now, project_id))
        return cloned

    def get_preferences(self, project_id: str) -> DirectorPreferences:
        return self.get_project(project_id).preferences()

    def save_preferences(self, project_id: str, prefs: DirectorPreferences) -> DirectorPreferences:
        self.get_project(project_id)
        now = _utcnow()
        with self._connect() as conn:
            conn.execute(
                "UPDATE projects SET preferences_json = ?, updated_at = ? WHERE project_id = ?",
                (prefs.model_dump_json(), now, project_id),
            )
        return prefs

    def restore_shot_version(self, project_id: str, shot_id: str, version: int) -> Shot:
        """Restaura una version historica de la toma creando una nueva version actual."""
        history = self.get_shot_history(project_id, shot_id)
        target = next((s for s in history if s.version == version), None)
        if target is None:
            raise KeyError(f"Version v{version} no encontrada para toma {shot_id}.")
        restored = target.model_copy(deep=True)
        restored.status = ShotStatus.PROPOSED
        return self.save_new_shot_version(project_id, restored)

    # ------------------------------------------------------------------
    # Propuestas globales alternativas (Fase 2 - Seccion 9)
    # ------------------------------------------------------------------

    def save_proposal(
        self,
        project_id: str,
        *,
        style: str,
        label: str,
        bibles: list[ContinuityBible],
        beats: list[BeatOutput],
        is_active: bool = False,
    ) -> ProposalRecord:
        """Guarda una propuesta global alternativa sin sobrescribir la continuidad principal."""
        self.get_project(project_id)
        prop_id = f"prop-{uuid.uuid4().hex[:8]}"
        now = _utcnow()
        with self._connect() as conn:
            if is_active:
                conn.execute("UPDATE proposals SET is_active = 0 WHERE project_id = ?", (project_id,))
            conn.execute(
                """
                INSERT INTO proposals (
                    proposal_id, project_id, style, label, is_active, bibles_json, beats_json, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    prop_id,
                    project_id,
                    style,
                    label,
                    1 if is_active else 0,
                    json.dumps([b.model_dump() for b in bibles], ensure_ascii=False),
                    json.dumps([b.model_dump() for b in beats], ensure_ascii=False),
                    now,
                ),
            )
            conn.execute("UPDATE projects SET updated_at = ? WHERE project_id = ?", (now, project_id))
        return self.get_proposal(project_id, prop_id)

    def list_proposals(self, project_id: str) -> list[ProposalRecord]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM proposals WHERE project_id = ? ORDER BY created_at DESC",
                (project_id,),
            ).fetchall()
        return [self._row_to_proposal(r) for r in rows]

    def get_proposal(self, project_id: str, proposal_id: str) -> ProposalRecord:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM proposals WHERE project_id = ? AND proposal_id = ?",
                (project_id, proposal_id),
            ).fetchone()
        if row is None:
            raise KeyError(f"Propuesta no encontrada: {proposal_id}")
        return self._row_to_proposal(row)

    def activate_proposal(self, project_id: str, proposal_id: str) -> list[Shot]:
        """Promueve una propuesta alternativa como secuencia activa respetando tomas `locked`."""
        prop = self.get_proposal(project_id, proposal_id)
        for bible in prop.bibles:
            self.save_bible(project_id, bible)
        all_shots: list[Shot] = []
        for beat in prop.beats:
            all_shots.extend(self.save_beat_result(project_id, beat))
        with self._connect() as conn:
            conn.execute("UPDATE proposals SET is_active = 0 WHERE project_id = ?", (project_id,))
            conn.execute(
                "UPDATE proposals SET is_active = 1 WHERE project_id = ? AND proposal_id = ?",
                (project_id, proposal_id),
            )
        return all_shots

    @staticmethod
    def _row_to_proposal(row: sqlite3.Row) -> ProposalRecord:
        return ProposalRecord(
            proposal_id=row["proposal_id"],
            project_id=row["project_id"],
            style=row["style"],
            label=row["label"],
            is_active=bool(row["is_active"]),
            bibles=[ContinuityBible.model_validate(b) for b in json.loads(row["bibles_json"])],
            beats=[BeatOutput.model_validate(b) for b in json.loads(row["beats_json"])],
            created_at=row["created_at"],
        )

    # ------------------------------------------------------------------
    # Vinculo shot_id <-> trabajos y resultados de Wan2GP (Fase 5)
    # ------------------------------------------------------------------

    def create_wan2gp_job(
        self,
        *,
        job_id: str,
        project_id: str,
        shot_id: str,
        shot_version: int | None,
        mode: str,
        resolution: str,
        dry_run: bool,
        queue_zip_path: str,
        output_dir: str,
        log_path: str,
    ) -> dict:
        self.get_project(project_id)
        now = _utcnow()
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO wan2gp_jobs (
                    job_id, project_id, shot_id, shot_version, mode, resolution,
                    dry_run, status, queue_zip_path, output_dir, log_path,
                    result_files_json, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, 'running', ?, ?, ?, '[]', ?)
                """,
                (
                    job_id,
                    project_id,
                    shot_id,
                    shot_version,
                    mode,
                    resolution,
                    1 if dry_run else 0,
                    queue_zip_path,
                    output_dir,
                    log_path,
                    now,
                ),
            )
        return self.get_wan2gp_job(job_id)

    def update_wan2gp_job(
        self,
        job_id: str,
        *,
        status: str,
        result_files: list[str] | None = None,
        error_message: str | None = None,
    ) -> dict:
        now = _utcnow() if status in ("completed", "error", "cancelled") else None
        with self._connect() as conn:
            conn.execute(
                """
                UPDATE wan2gp_jobs
                SET status = ?,
                    result_files_json = COALESCE(?, result_files_json),
                    error_message = ?,
                    finished_at = COALESCE(?, finished_at)
                WHERE job_id = ?
                """,
                (
                    status,
                    json.dumps(result_files, ensure_ascii=False) if result_files is not None else None,
                    error_message,
                    now,
                    job_id,
                ),
            )
        return self.get_wan2gp_job(job_id)

    def get_wan2gp_job(self, job_id: str) -> dict:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM wan2gp_jobs WHERE job_id = ?", (job_id,)).fetchone()
        if row is None:
            raise KeyError(f"Trabajo Wan2GP no encontrado: {job_id}")
        d = dict(row)
        d["dry_run"] = bool(d["dry_run"])
        d["result_files"] = json.loads(d.pop("result_files_json") or "[]")
        return d

    def list_wan2gp_jobs(self, project_id: str) -> list[dict]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM wan2gp_jobs WHERE project_id = ? ORDER BY created_at DESC",
                (project_id,),
            ).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            d["dry_run"] = bool(d["dry_run"])
            d["result_files"] = json.loads(d.pop("result_files_json") or "[]")
            out.append(d)
        return out

    # ------------------------------------------------------------------
    # Copias de seguridad (Seccion 15: un solo archivo)
    # ------------------------------------------------------------------

    def export_backup(self, project_id: str) -> dict:
        proj = self.get_project(project_id)
        with self._connect() as conn:
            bibles = [
                dict(r)
                for r in conn.execute(
                    "SELECT * FROM bibles WHERE project_id = ? ORDER BY bible_id, version", (project_id,)
                ).fetchall()
            ]
            beats = [
                dict(r)
                for r in conn.execute(
                    "SELECT * FROM beats WHERE project_id = ? ORDER BY scene_id, beat_id", (project_id,)
                ).fetchall()
            ]
            shots = [
                dict(r)
                for r in conn.execute(
                    "SELECT * FROM shots WHERE project_id = ? ORDER BY shot_id, version", (project_id,)
                ).fetchall()
            ]
        return {
            "backup_version": "1.0",
            "schema_version": SCHEMA_VERSION,
            "exported_at": _utcnow(),
            "project": proj.__dict__,
            "bibles": bibles,
            "beats": beats,
            "shots": shots,
        }

    def import_backup(self, backup: dict, *, overwrite: bool = False) -> str:
        proj = backup["project"]
        pid = proj["project_id"]
        with self._connect() as conn:
            exists = conn.execute("SELECT 1 FROM projects WHERE project_id = ?", (pid,)).fetchone()
            if exists:
                if not overwrite:
                    raise ValueError(f"El proyecto {pid} ya existe. Usa overwrite=True para reemplazarlo.")
                conn.execute("DELETE FROM projects WHERE project_id = ?", (pid,))

            conn.execute(
                """
                INSERT INTO projects (
                    project_id, name, source_text, aspect_ratio, visual_tone, era,
                    prompt_language, target_duration_seconds, clip_duration_min,
                    clip_duration_limit, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    proj["project_id"],
                    proj["name"],
                    proj["source_text"],
                    proj["aspect_ratio"],
                    proj["visual_tone"],
                    proj["era"],
                    proj["prompt_language"],
                    proj["target_duration_seconds"],
                    proj["clip_duration_min"],
                    proj["clip_duration_limit"],
                    proj["created_at"],
                    proj["updated_at"],
                ),
            )
            for b in backup.get("bibles", []):
                conn.execute(
                    """
                    INSERT INTO bibles (project_id, bible_id, scene_id, version, payload_json, created_at)
                    VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    (pid, b["bible_id"], b["scene_id"], b["version"], b["payload_json"], b["created_at"]),
                )
            for bt in backup.get("beats", []):
                conn.execute(
                    """
                    INSERT INTO beats (
                        project_id, scene_id, beat_id, source_span_start, source_span_end,
                        source_text, dramatic_intent, bible_id, bible_version,
                        open_assumptions_json, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        pid,
                        bt["scene_id"],
                        bt["beat_id"],
                        bt["source_span_start"],
                        bt["source_span_end"],
                        bt["source_text"],
                        bt["dramatic_intent"],
                        bt["bible_id"],
                        bt["bible_version"],
                        bt["open_assumptions_json"],
                        bt["updated_at"],
                    ),
                )
            for sh in backup.get("shots", []):
                conn.execute(
                    """
                    INSERT INTO shots (
                        project_id, scene_id, beat_id, shot_id, version,
                        is_current, status, order_idx, payload_json, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        pid,
                        sh["scene_id"],
                        sh["beat_id"],
                        sh["shot_id"],
                        sh["version"],
                        sh["is_current"],
                        sh["status"],
                        sh["order_idx"],
                        sh["payload_json"],
                        sh["created_at"],
                    ),
                )
        return pid
