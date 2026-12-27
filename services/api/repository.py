from __future__ import annotations

import json
import sqlite3
import uuid
from pathlib import Path
from typing import Any

from interview_data_factory.common import utc_now

from .content import ContentLibrary
from .database import Database
from .follow_up import PROJECT_FOLLOW_UP, PROJECT_INTRO


# Count answers against the session index in the same read as the session.
# In particular, listing N sessions must not open N additional connections.
_SESSION_SELECT = """
    SELECT s.*, (SELECT COUNT(*) FROM attempts a WHERE a.session_id = s.id) AS answered_count
    FROM sessions s
"""


class RepositoryError(RuntimeError):
    def __init__(self, code: str, status: int = 409):
        self.code = code
        self.status = status
        super().__init__(code)


class Repository:
    def __init__(self, database: Database, library: ContentLibrary, *, agent_mode: str = "", question_audio: bool = False):
        self.database = database
        self.library = library
        self.agent_mode = agent_mode
        self.question_audio = question_audio

    @staticmethod
    def _project_follow_up(connection: sqlite3.Connection, session_id: str) -> dict[str, Any] | None:
        row = connection.execute(
            "SELECT result_json FROM project_follow_ups WHERE session_id = ?", (session_id,),
        ).fetchone()
        return json.loads(row["result_json"]) if row else None

    def _session_question(self, question_id: str, follow_up: dict[str, Any] | None) -> dict[str, Any]:
        _, question = self.library.question(question_id)
        if question_id == PROJECT_FOLLOW_UP and follow_up and "prompt" in follow_up:
            return {**question, "prompt": follow_up["prompt"], "hint": follow_up["hint"], "expected_points": []}
        return question

    @staticmethod
    def _attempt(row: sqlite3.Row) -> dict[str, Any]:
        value = dict(row)
        audio_path = value.pop("audio_path")
        audio_mime = value.pop("audio_mime")
        audio_sha256 = value.pop("audio_sha256")
        audio_size = value.pop("audio_size")
        value["audio"] = None
        if audio_path:
            value["audio"] = {
                "url": f"/api/attempts/{value['id']}/audio",
                "mime": audio_mime,
                "sha256": audio_sha256,
                "size": audio_size,
            }
        value["review_resolved"] = bool(value.pop("review_resolved_at"))
        return value

    @staticmethod
    def _session_summary(row: sqlite3.Row) -> dict[str, Any]:
        value = dict(row)
        question_ids = json.loads(value.pop("question_ids"))
        value.update({
            "question_count": len(question_ids),
            "report_url": f"/reports/{value['id']}",
        })
        return value

    def topic_progress(self) -> dict[str, dict[str, Any]]:
        with self.database.connect() as connection:
            rows = connection.execute(
                """SELECT topic_id, COUNT(*) AS attempts, MAX(created_at) AS last_attempt_at
                   FROM attempts GROUP BY topic_id"""
            ).fetchall()
            last_scores = connection.execute(
                """SELECT a.topic_id, a.self_score FROM attempts a
                   JOIN (SELECT topic_id, MAX(created_at) AS created_at FROM attempts GROUP BY topic_id) b
                   ON a.topic_id = b.topic_id AND a.created_at = b.created_at"""
            ).fetchall()
        progress = {
            row["topic_id"]: {
                "attempts": row["attempts"],
                "last_attempt_at": row["last_attempt_at"],
                "last_self_score": None,
            }
            for row in rows
        }
        for row in last_scores:
            progress[row["topic_id"]]["last_self_score"] = row["self_score"]
        return progress

    def create_practice(self, payload: dict[str, Any]) -> dict[str, Any]:
        attempt_id = uuid.uuid4().hex
        with self.database.connect() as connection:
            connection.execute(
                """INSERT INTO attempts
                   (id, session_id, topic_id, question_id, manual_transcript, self_score, note, duration_ms, created_at)
                   VALUES (?, NULL, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    attempt_id,
                    payload["topic_id"],
                    payload["question_id"],
                    payload["manual_transcript"],
                    payload["self_score"],
                    payload["note"],
                    payload["duration_ms"],
                    utc_now(),
                ),
            )
        return self.get_attempt(attempt_id)

    def get_attempt(self, attempt_id: str) -> dict[str, Any]:
        with self.database.connect() as connection:
            row = connection.execute("SELECT * FROM attempts WHERE id = ?", (attempt_id,)).fetchone()
        if not row:
            raise RepositoryError("attempt_not_found", 404)
        return self._attempt(row)

    def get_attempt_with_content(self, attempt_id: str) -> dict[str, Any]:
        attempt = self.get_attempt(attempt_id)
        topic, _ = self.library.question(attempt["question_id"])
        follow_up = None
        if attempt["session_id"] and attempt["question_id"] == PROJECT_FOLLOW_UP:
            with self.database.connect() as connection:
                follow_up = self._project_follow_up(connection, attempt["session_id"])
        question = self._session_question(attempt["question_id"], follow_up)
        return {**attempt, "topic_title": topic["title"], "question_prompt": question["prompt"]}

    def create_session(self, mode: str) -> dict[str, Any]:
        session_id = uuid.uuid4().hex
        question_ids = self.library.session_question_ids(mode)
        with self.database.connect() as connection:
            connection.execute(
                "INSERT INTO sessions (id, mode, status, question_ids, created_at) VALUES (?, ?, 'active', ?, ?)",
                (session_id, mode, json.dumps(question_ids), utc_now()),
            )
        return self.get_session(session_id)

    def get_session(self, session_id: str) -> dict[str, Any]:
        with self.database.connect() as connection:
            row = connection.execute(_SESSION_SELECT + " WHERE s.id = ?", (session_id,)).fetchone()
            if not row:
                raise RepositoryError("session_not_found", 404)
            current_question = None
            current_attempt = None
            follow_up = None
            if row["status"] == "active":
                question_ids = json.loads(row["question_ids"])
                question_id = question_ids[row["current_index"]]
                if question_id == PROJECT_FOLLOW_UP:
                    follow_up = self._project_follow_up(connection, session_id)
                current_question = self._session_question(question_id, follow_up)
                current_attempt = connection.execute(
                    "SELECT id, audio_path FROM attempts WHERE session_id = ? AND question_id = ?",
                    (session_id, question_id),
                ).fetchone()
        return {
            **self._session_summary(row),
            "current_index": row["current_index"],
            "current_question": current_question,
            "current_attempt_id": current_attempt["id"] if current_attempt else None,
            "current_attempt_has_audio": bool(current_attempt and current_attempt["audio_path"]),
            "agent_fixture": self.agent_mode == "fixture",
            "agent_model_experiment": self.agent_mode == "model",
            "agent_question_audio": self.question_audio,
            "project_follow_up": follow_up,
        }

    def answer_session(self, session_id: str, payload: dict[str, Any]) -> dict[str, Any]:
        attempt_id = uuid.uuid4().hex
        with self.database.connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute("SELECT * FROM sessions WHERE id = ?", (session_id,)).fetchone()
            if not row:
                raise RepositoryError("session_not_found", 404)
            if row["status"] != "active":
                raise RepositoryError("session_already_completed")
            if row["revision"] != payload["expected_revision"]:
                raise RepositoryError("session_revision_conflict")
            question_ids = json.loads(row["question_ids"])
            question_id = question_ids[row["current_index"]]
            existing = connection.execute(
                "SELECT 1 FROM attempts WHERE session_id = ? AND question_id = ?", (session_id, question_id)
            ).fetchone()
            if existing:
                raise RepositoryError("answer_already_submitted")
            topic, _ = self.library.question(question_id)
            connection.execute(
                """INSERT INTO attempts
                   (id, session_id, topic_id, question_id, manual_transcript, self_score, note, duration_ms, created_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    attempt_id,
                    session_id,
                    topic["id"],
                    question_id,
                    payload["manual_transcript"],
                    payload["self_score"],
                    payload["note"],
                    payload["duration_ms"],
                    utc_now(),
                ),
            )
            connection.execute(
                "UPDATE sessions SET revision = revision + 1 WHERE id = ?", (session_id,)
            )
        return {"attempt": self.get_attempt(attempt_id), "session": self.get_session(session_id)}

    def project_follow_up_input(self, session_id: str, expected_revision: int) -> dict[str, Any]:
        session = self.get_session(session_id)
        if session["status"] != "active":
            raise RepositoryError("session_already_completed")
        if session["revision"] != expected_revision:
            raise RepositoryError("session_revision_conflict")
        if session["mode"] != "standard" or session["current_question"]["id"] != PROJECT_INTRO:
            raise RepositoryError("follow_up_not_available")
        if not session["current_attempt_id"]:
            raise RepositoryError("answer_required")
        return self.get_attempt(session["current_attempt_id"])

    def advance_session(
        self, session_id: str, expected_revision: int, follow_up: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        with self.database.connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute("SELECT * FROM sessions WHERE id = ?", (session_id,)).fetchone()
            if not row:
                raise RepositoryError("session_not_found", 404)
            if row["status"] != "active":
                raise RepositoryError("session_already_completed")
            if row["revision"] != expected_revision:
                raise RepositoryError("session_revision_conflict")
            question_ids = json.loads(row["question_ids"])
            question_id = question_ids[row["current_index"]]
            answered = connection.execute(
                "SELECT id FROM attempts WHERE session_id = ? AND question_id = ?", (session_id, question_id)
            ).fetchone()
            if not answered:
                raise RepositoryError("answer_required")
            if follow_up is not None:
                next_questions = question_ids[row["current_index"]:row["current_index"] + 2]
                if next_questions != [PROJECT_INTRO, PROJECT_FOLLOW_UP] or answered["id"] != follow_up["attempt_id"]:
                    raise RepositoryError("follow_up_not_available")
                connection.execute(
                    "INSERT INTO project_follow_ups (session_id, result_json) VALUES (?, ?)",
                    (session_id, json.dumps(follow_up, ensure_ascii=False)),
                )
            is_last = row["current_index"] == len(question_ids) - 1
            if is_last:
                connection.execute(
                    """UPDATE sessions SET status = 'completed', completed_at = ?, revision = revision + 1
                       WHERE id = ?""",
                    (utc_now(), session_id),
                )
            else:
                connection.execute(
                    """UPDATE sessions SET current_index = current_index + 1, revision = revision + 1
                       WHERE id = ?""",
                    (session_id,),
                )
        return self.get_session(session_id)

    def attach_audio(
        self, attempt_id: str, relative_path: str, mime: str, sha256: str, size: int,
    ) -> tuple[dict[str, Any], bool]:
        with self.database.connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            current = connection.execute("SELECT * FROM attempts WHERE id = ?", (attempt_id,)).fetchone()
            if not current:
                raise RepositoryError("attempt_not_found", 404)
            if current["audio_path"]:
                if current["audio_sha256"] == sha256 and current["audio_size"] == size:
                    return self._attempt(current), False
                raise RepositoryError("audio_already_attached")
            connection.execute(
                """UPDATE attempts SET audio_path = ?, audio_mime = ?, audio_sha256 = ?, audio_size = ?
                   WHERE id = ?""",
                (relative_path, mime, sha256, size, attempt_id),
            )
            attached = connection.execute("SELECT * FROM attempts WHERE id = ?", (attempt_id,)).fetchone()
            return self._attempt(attached), True

    def audio_location(self, attempt_id: str) -> tuple[str, str]:
        with self.database.connect() as connection:
            row = connection.execute(
                "SELECT audio_path, audio_mime FROM attempts WHERE id = ?", (attempt_id,)
            ).fetchone()
        if not row:
            raise RepositoryError("attempt_not_found", 404)
        if not row["audio_path"]:
            raise RepositoryError("audio_not_found", 404)
        return row["audio_path"], row["audio_mime"]

    def mark_review(self, attempt_id: str, resolved: bool) -> dict[str, Any]:
        self.get_attempt(attempt_id)
        with self.database.connect() as connection:
            connection.execute(
                "UPDATE attempts SET review_resolved_at = ? WHERE id = ?",
                (utc_now() if resolved else None, attempt_id),
            )
        return self.get_attempt(attempt_id)

    def attempt_history(self, scope: str, offset: int, limit: int) -> dict[str, Any]:
        # The dashboard only previews six entries. Page through the full queue
        # separately, without returning recording paths, blobs or upload metadata.
        where = {
            "answers": "1 = 1",
            "practice": "session_id IS NULL",
            "review": "self_score < 2 AND review_resolved_at IS NULL",
        }[scope]
        with self.database.connect() as connection:
            connection.execute("BEGIN")
            total = connection.execute(f"SELECT COUNT(*) FROM attempts WHERE {where}").fetchone()[0]
            rows = connection.execute(
                f"""SELECT id, session_id, topic_id, question_id, manual_transcript, self_score,
                           duration_ms, created_at, audio_path IS NOT NULL AS has_audio,
                           review_resolved_at IS NOT NULL AS review_resolved
                    FROM attempts WHERE {where} ORDER BY created_at DESC, rowid DESC LIMIT ? OFFSET ?""",
                (limit, offset),
            ).fetchall()
            items = []
            for row in rows:
                topic, question = self.library.question(row["question_id"])
                original_prompt = question["prompt"]
                if row["session_id"] and row["question_id"] == PROJECT_FOLLOW_UP:
                    follow_up = self._project_follow_up(connection, row["session_id"])
                    question = self._session_question(row["question_id"], follow_up)
                items.append({
                    **dict(row), "topic_title": topic["title"], "question_prompt": question["prompt"],
                    "has_audio": bool(row["has_audio"]), "review_resolved": bool(row["review_resolved"]),
                    "expected_points": question.get("expected_points", []),
                    "custom_prompt": question["prompt"] != original_prompt,
                })
        return {"items": items, "total": total}

    def list_sessions(self) -> list[dict[str, Any]]:
        with self.database.connect() as connection:
            rows = connection.execute(_SESSION_SELECT + " ORDER BY s.created_at DESC, s.rowid DESC").fetchall()
        return [self._session_summary(row) for row in rows]

    def report(self, session_id: str) -> dict[str, Any]:
        session = self.get_session(session_id)
        with self.database.connect() as connection:
            rows = connection.execute(
                "SELECT * FROM attempts WHERE session_id = ? ORDER BY created_at", (session_id,)
            ).fetchall()
            follow_up = self._project_follow_up(connection, session_id)
        attempts = []
        for row in rows:
            attempt = self._attempt(row)
            topic, _ = self.library.question(attempt["question_id"])
            question = self._session_question(attempt["question_id"], follow_up)
            attempts.append({
                **attempt,
                "topic_title": topic["title"],
                "question_prompt": question["prompt"],
                "question_kind": question["kind"],
                "expected_points": question["expected_points"],
                "project_follow_up": follow_up if attempt["question_id"] == PROJECT_FOLLOW_UP else None,
            })
        score_counts = {str(score): sum(a["self_score"] == score for a in attempts) for score in range(3)}
        return {
            "session": session,
            "evaluation_type": "user_self_assessment",
            "score_scale": {"0": "还不能完成", "1": "勉强完成但不稳定", "2": "清楚完成"},
            "score_counts": score_counts,
            "attempts": attempts,
        }

    def dashboard(self) -> dict[str, Any]:
        with self.database.connect() as connection:
            connection.execute("BEGIN")
            recent = connection.execute(_SESSION_SELECT + " ORDER BY s.created_at DESC, s.rowid DESC LIMIT 4").fetchall()
            active = connection.execute(
                _SESSION_SELECT + " WHERE s.status = 'active' ORDER BY s.created_at DESC, s.rowid DESC LIMIT 1"
            ).fetchone()
            answers = connection.execute("SELECT COUNT(*) FROM attempts").fetchone()[0]
            completed = connection.execute("SELECT COUNT(*) FROM sessions WHERE status = 'completed'").fetchone()[0]
            review_count = connection.execute(
                "SELECT COUNT(*) FROM attempts WHERE self_score < 2 AND review_resolved_at IS NULL"
            ).fetchone()[0]
            review_rows = connection.execute(
                """SELECT * FROM attempts WHERE self_score < 2 AND review_resolved_at IS NULL
                   ORDER BY created_at DESC, rowid DESC LIMIT 6"""
            ).fetchall()
            follow_ups = {
                row["session_id"]: self._project_follow_up(connection, row["session_id"])
                for row in review_rows if row["session_id"] and row["question_id"] == PROJECT_FOLLOW_UP
            }
        reviews = []
        for row in review_rows:
            attempt = self._attempt(row)
            topic, original = self.library.question(attempt["question_id"])
            question = self._session_question(attempt["question_id"], follow_ups.get(attempt["session_id"]))
            reviews.append({
                **attempt, "topic_title": topic["title"], "question_prompt": question["prompt"],
                "custom_prompt": question["prompt"] != original["prompt"],
            })
        return {
            "answers_count": answers,
            "completed_sessions": completed,
            "review_count": review_count,
            "reviews": reviews,
            "recent_sessions": [self._session_summary(row) for row in recent],
            "active_session": self._session_summary(active) if active else None,
            "topic_progress": self.topic_progress(),
        }
