"""Qt queue, session history and job registry for GUI downloads."""
from __future__ import annotations

from pathlib import Path
from uuid import uuid4

from PySide6.QtCore import Property, QAbstractListModel, QModelIndex, QObject, Qt, Signal, Slot

from src.shared.download_recovery import valid_job_id
from src.shared.media import VideoObject, quality_requires_premium, select_allowed_quality
from src.shared.output_targets import OutputTargets

from .config import app_settings


def _job_id(video: VideoObject) -> str:
    if video.identifier is None or video.identifier == "":
        video.identifier = uuid4().hex
    if not valid_job_id(video.identifier):
        raise ValueError("Invalid download job ID")
    return video.identifier


class SessionDownloadModel(QAbstractListModel):
    """Small session snapshots, independent of queue removal and persistent history."""

    _fields = ("jobId", "title", "author", "selectedQuality", "progress", "status")
    _roles = _fields + ("attached", "filename", "resultId", "hasErrorDetails")

    _role_ids = {name: Qt.ItemDataRole.UserRole + i for i, name in enumerate(_roles, 1)}
    _role_names = {role: name.encode() for name, role in _role_ids.items()}

    def __init__(self, source):
        super().__init__(source)
        self._source = source
        self._items = []
        self._active_rows: dict[str, int] = {}
        source.dataChanged.connect(self._record_changes)
        source.rowsAboutToBeRemoved.connect(self._detach_rows)

    def roleNames(self):
        return self._role_names

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self._items)

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        field_index = role - Qt.ItemDataRole.UserRole - 1
        if index.isValid() and 0 <= index.row() < len(self._items) and 0 <= field_index < len(self._roles):
            return self._items[index.row()][self._roles[field_index]]
        return None

    def _record_changes(self, first, last, roles):
        if roles and not self._source.history_roles.intersection(roles):
            return
        # Removing a queue row renumbers every subsequent title. Session titles are unnumbered.
        if roles == [self._source.TitleRole]:
            return
        for source_row in range(first.row(), last.row() + 1):
            item = self._source._items[source_row]
            job_id = item["jobId"]
            row = self._active_rows.get(job_id)
            if row is None and item["status"] not in {"queued", "waiting", "downloading"}:
                continue  # Restoring or preparing a row does not start a session download.
            if row is not None and roles == [self._source.ProgressRole]:
                self._items[row]["progress"] = item["progress"]
                self._notify(row, ["progress"])
                continue
            snapshot = {field: item[field] for field in self._fields}
            snapshot["attached"] = True
            complete = item["status"] == "completed"
            snapshot["filename"] = item.get("filename", "") if complete else ""
            snapshot["resultId"] = item.get("resultId", "") if complete else ""
            snapshot["hasErrorDetails"] = bool(item.get("errorDetails") or item.get("errorId"))
            if complete and item.get("skipped"):
                snapshot["status"] = "skipped"
            if row is None:
                row = len(self._items)
                self.beginInsertRows(QModelIndex(), row, row)
                self._items.append(snapshot)
                self._active_rows[job_id] = row
                self.endInsertRows()
            elif self._items[row] != snapshot:
                changed = [key for key, value in snapshot.items() if self._items[row][key] != value]
                self._items[row] = snapshot
                self._notify(row, changed)

    def _notify(self, row, fields):
        index = self.index(row, 0)
        self.dataChanged.emit(index, index, [self._role_ids[field] for field in fields])

    def _detach_rows(self, _parent, first, last):
        for item in self._source._items[first:last + 1]:
            row = self._active_rows.pop(item["jobId"], None)
            if row is not None:
                item["_session_row"] = row
                self._items[row]["attached"] = False
                self._notify(row, ["attached"])

    def reattach(self, item):
        row = item.pop("_session_row", None)
        if row is not None:
            self._active_rows[item["jobId"]] = row
            self._items[row]["attached"] = True
            self._notify(row, ["attached"])


class DownloadListModel(QAbstractListModel):
    selectedCountChanged = Signal()
    removableCountChanged = Signal()

    _removable = {"pending", "cancelled", "failed"}
    _active = {"queued", "waiting", "downloading", "remuxing", "finishing", "stopping"}

    @Slot(str, result=bool)
    def is_editable(self, status: str) -> bool:
        return status in self._removable

    @Slot(str, result=bool)
    def is_active(self, status: str) -> bool:
        return status in self._active

    @Slot(str, result=bool)
    def quality_requires_premium(self, quality: str) -> bool:
        return quality_requires_premium(quality)

    @Property(int, notify=removableCountChanged)
    def removableCount(self):
        return self._removable_count

    @Property(int, notify=selectedCountChanged)
    def selectedCount(self):
        return self._selected_count

    JobIdRole = Qt.ItemDataRole.UserRole + 1
    TitleRole = Qt.ItemDataRole.UserRole + 2
    AuthorRole = Qt.ItemDataRole.UserRole + 3
    DurationRole = Qt.ItemDataRole.UserRole + 4
    AvailableQualitiesRole = Qt.ItemDataRole.UserRole + 5
    SelectedQualityRole = Qt.ItemDataRole.UserRole + 6
    ProgressRole = Qt.ItemDataRole.UserRole + 7
    SelectedRole = Qt.ItemDataRole.UserRole + 8
    StatusRole = Qt.ItemDataRole.UserRole + 9
    ErrorIdRole = Qt.ItemDataRole.UserRole + 10
    PreparationRole = Qt.ItemDataRole.UserRole + 11

    _fields = {
        JobIdRole: "jobId", TitleRole: "title", AuthorRole: "author", DurationRole: "duration",
        AvailableQualitiesRole: "availableQualities", SelectedQualityRole: "selectedQuality",
        ProgressRole: "progress", SelectedRole: "selected", StatusRole: "status",
        ErrorIdRole: "errorId", PreparationRole: "preparation",
    }
    _role_names = {role: field.encode() for role, field in _fields.items()}
    history_roles = frozenset((TitleRole, AuthorRole, SelectedQualityRole, ProgressRole, StatusRole, ErrorIdRole))

    def __init__(self, parent=None, premium_access=None):
        super().__init__(parent)
        self._items = []
        self._selected_count: int = 0
        self._removable_count: int = 0
        self._row_by_id: dict[str, int] = {}
        self._resumable: dict[str, VideoObject] = {}
        self._premium_access = premium_access or (lambda: False)
        self.session_history = SessionDownloadModel(self)
        self.rowsInserted.connect(self.removableCountChanged)
        self.rowsRemoved.connect(self.removableCountChanged)
        app_settings.qualityChanged.connect(self.update_all_qualities)

    def has_premium_access(self) -> bool:
        return bool(self._premium_access())

    def update_all_qualities(self, new_quality_idx: int) -> None:
        preferred = app_settings.mappings_quality.get(new_quality_idx, "best")
        premium = self.has_premium_access()
        for row, item in enumerate(self._items):
            if item["status"] in self._removable:
                self._apply_preference(row, preferred, premium)

    def _apply_preference(self, row: int, default: str | int, premium: bool) -> None:
        item = self._items[row]
        quality = select_allowed_quality(item["qualityOverride"] or default, item["availableQualities"], premium)
        self._set_quality(row, quality)

    def _set_quality(self, row: int, quality: str, *, preference_changed: bool = False) -> None:
        item = self._items[row]
        item["_video"].selected_quality = quality or None
        if item["selectedQuality"] != quality or preference_changed:
            item["selectedQuality"] = quality
            index = self.index(row, 0)
            self.dataChanged.emit(index, index, [self.SelectedQualityRole])

    def enforce_quality_access(self) -> None:
        self.update_all_qualities(app_settings.quality)

    def roleNames(self):
        return self._role_names

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self._items)

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        if not index.isValid() or not 0 <= index.row() < len(self._items):
            return None
        item = self._items[index.row()]
        if role == self.TitleRole:
            return f"{index.row() + 1}) {item['title']}"
        if role == self.PreparationRole:
            if item.get("loading"):
                return "loading"
            return "listed" if item["_video"].pending_template else ""
        field = self._fields.get(role)
        return item[field] if field else None

    def _display_duration(self, video: VideoObject) -> str:
        metadata = getattr(video, "library_metadata", None)
        if metadata and metadata.media_kind == "image":
            return self.tr("Image")
        return self.tr("%d min") % int(video.length) if video.length is not None else "N/A"

    def _index_resumable(self, item) -> None:
        job = item["jobId"]
        if item["status"] in {"cancelled", "failed", "waiting"}:
            self._resumable[job] = item["_video"]
        else:
            self._resumable.pop(job, None)

    def blocked_output_paths(self, job_id: str) -> tuple[Path, ...]:
        """Snapshot paths for the worker without scanning unrelated queue rows."""
        return tuple(Path(video.output_path) for job, video in self._resumable.items()
                     if job != job_id and video.output_path)

    def add_video(self, video: VideoObject, preferred_quality: str) -> str:
        """Add a prepared media row to the downloads model."""
        job_id = _job_id(video)
        if job_id in self._row_by_id:
            raise ValueError("Duplicate download job ID")
        status = getattr(video, "status", "pending")
        override = video.selected_quality if status in {"cancelled", "failed"} else None
        selected_quality = select_allowed_quality(override or preferred_quality, video.qualities, self.has_premium_access())
        video.selected_quality = selected_quality or None
        item_data = {
            "jobId": job_id,
            "title": video.title,
            "author": video.author,
            "duration": self._display_duration(video),
            "availableQualities": [str(quality) for quality in video.qualities],
            "selectedQuality": selected_quality,
            "qualityOverride": override,
            "progress": 0,
            "selected": False,
            "status": status,
            "errorId": "",
            "_video": video,
        }
        row = len(self._items)
        self.beginInsertRows(QModelIndex(), row, row)
        self._items.append(item_data)
        self._removable_count += int(status in self._removable)
        self._row_by_id[job_id] = row
        self._index_resumable(item_data)
        self.endInsertRows()
        return selected_quality

    def remove_video(self, job_id: str) -> bool:
        row = self._row_by_id.get(str(job_id))
        if row is None:
            return False
        self._remove_range(row, row)
        return True

    def _remove_range(self, first: int, last: int) -> None:
        self.beginRemoveRows(QModelIndex(), first, last)
        removed = self._items[first:last + 1]
        del self._items[first:last + 1]
        selected = sum(item["selected"] for item in removed)
        self._selected_count -= selected
        self._removable_count -= sum(item["status"] in self._removable for item in removed)
        for item in removed:
            del self._row_by_id[item["jobId"]]
            self._resumable.pop(item["jobId"], None)
        for row in range(first, len(self._items)):
            self._row_by_id[self._items[row]["jobId"]] = row
        self.endRemoveRows()
        if selected:
            self.selectedCountChanged.emit()
        if first < len(self._items):
            self.dataChanged.emit(self.index(first), self.index(len(self._items) - 1), [self.TitleRole])

    @staticmethod
    def _groups(rows):
        # One Qt change per contiguous block, including when removing the entire queue.
        blocks = []
        for position, row in rows:
            if not blocks or position != blocks[-1][0] + len(blocks[-1][1]):
                blocks.append((position, []))
            blocks[-1][1].append(row)
        return blocks

    def remove_inactive(self, active_jobs: set[str]) -> list[str]:
        """Remove idle blocks while active writers finish cooperative cancellation."""
        rows = [(i, item) for i, item in enumerate(self._items) if item["jobId"] not in active_jobs]
        self._take_rows(rows)
        return [item["jobId"] for _, item in rows]

    def take_prepared(self, job_id, active_jobs):
        if job_id:
            row = self._row_by_id.get(job_id)
            if row is None:
                return []
            candidates = [(row, self._items[row])]
        else:
            candidates = enumerate(self._items)
        rows = [(i, item) for i, item in candidates
                if item["status"] in self._removable and item["jobId"] not in active_jobs]
        self._take_rows(rows)
        return rows

    def _take_rows(self, rows):
        for first, items in reversed(self._groups(rows)):
            self._remove_range(first, first + len(items) - 1)

    def restore_rows(self, rows):
        ids = {item["jobId"] for _, item in rows}
        if len(ids) != len(rows) or not ids.isdisjoint(self._row_by_id):
            raise ValueError("Duplicate download job ID")
        selected_before = self._selected_count
        for position, items in self._groups(rows):
            position = min(position, len(self._items))
            self.beginInsertRows(QModelIndex(), position, position + len(items) - 1)
            self._items[position:position] = items
            self._selected_count += sum(item["selected"] for item in items)
            self._removable_count += sum(item["status"] in self._removable for item in items)
            for item in items:
                self._index_resumable(item)
            for row in range(position, len(self._items)):
                self._row_by_id[self._items[row]["jobId"]] = row
            self.endInsertRows()
            default = app_settings.mappings_quality.get(app_settings.quality, "best")
            for offset, item in enumerate(items):
                self.session_history.reattach(item)
                self._apply_preference(position + offset, default, self.has_premium_access())
        if self._items:
            self.dataChanged.emit(self.index(0), self.index(len(self._items) - 1), [self.TitleRole])
        if self._selected_count != selected_before:
            self.selectedCountChanged.emit()

    def record_result(self, job_id, filename, skipped, *, result_id=""):
        """Publish the saved destination with the next completed status, never while finishing."""
        item = self._items[self._row_by_id[job_id]]
        item.update(filename=filename, skipped=skipped, resultId=result_id)

    def set_video_quality(self, job_id: str, new_quality: str, *, explicit: bool = True) -> bool:
        """Keep manual choices separate from defaults and automatic resolution."""
        row = self._row_by_id.get(job_id)
        if row is None or (quality_requires_premium(new_quality) and not self.has_premium_access()):
            return False
        item = self._items[row]
        if new_quality not in item["availableQualities"]:
            return False
        preference_changed = explicit and item["qualityOverride"] != new_quality
        if explicit:
            if item["status"] not in self._removable:
                return False
            item["qualityOverride"] = new_quality
        self._set_quality(row, new_quality, preference_changed=preference_changed)
        return True

    def restore_quality(self, job_id: str, quality: str) -> None:
        """Remember the requested stream while license startup may temporarily limit it."""
        row = self._row_by_id[job_id]
        item = self._items[row]
        if quality in item["availableQualities"]:
            item["qualityOverride"] = quality
            self._apply_preference(row, quality, self.has_premium_access())

    def recovery_entry(self, job_id: str):
        item = self._items[self._row_by_id[job_id]]
        return item["_video"], item["progress"], item["status"], item["qualityOverride"]

    def get_video(self, job_id: str) -> VideoObject | None:
        row = self._row_by_id.get(str(job_id))
        if row is None:
            return None
        return self._items[row]["_video"]

    def refresh_metadata(self, job_id: str) -> None:
        row = self._row_by_id.get(str(job_id))
        if row is None:
            return
        item = self._items[row]
        video = item["_video"]
        item.update(title=video.title, author=video.author,
                    duration=self._display_duration(video),
                    availableQualities=[str(quality) for quality in video.qualities])
        index = self.index(row, 0)
        self.dataChanged.emit(index, index, [self.TitleRole, self.AuthorRole, self.DurationRole,
                                            self.AvailableQualitiesRole, self.PreparationRole])

    def set_preparing(self, job_id: str, loading: bool) -> None:
        row = self._row_by_id.get(job_id)
        if row is not None and bool(self._items[row].get("loading")) != loading:
            self._items[row]["loading"] = loading
            index = self.index(row, 0)
            self.dataChanged.emit(index, index, [self.PreparationRole])

    def job_progress(self, job_id: str) -> float:
        row = self._row_by_id.get(str(job_id))
        return self._items[row]["progress"] if row is not None else 0

    def has_active_transfers(self) -> bool:
        return any(row["status"] in self._active for row in self._items)

    def get_status(self, job_id: str) -> str | None:
        row = self._row_by_id.get(str(job_id))
        if row is None:
            return None
        return self._items[row].get("status", "pending")

    def job_ids(self) -> list[str]:
        return [item["jobId"] for item in self._items]

    def selected_job_ids(self) -> list[str]:
        return [item["jobId"] for item in self._items if item.get("selected", False)]

    def set_selected(self, job_id: str, selected: bool) -> bool:
        row = self._row_by_id.get(str(job_id))
        if row is None:
            return False

        item = self._items[row]
        selected = bool(selected) and item["status"] in self._removable
        if item.get("selected") != selected:
            item["selected"] = selected
            self._selected_count += 1 if selected else -1
            self.selectedCountChanged.emit()
            idx = self.index(row, 0)
            self.dataChanged.emit(idx, idx, [self.SelectedRole])
        return True

    def set_all_selected(self, selected: bool) -> None:
        if not self._items:
            return

        changed_rows = []
        selected = bool(selected)
        for row, item in enumerate(self._items):
            checked = selected and item["status"] in self._removable
            if item.get("selected") != checked:
                item["selected"] = checked
                changed_rows.append(row)

        if changed_rows:
            self._selected_count = self._removable_count if selected else 0
            self.selectedCountChanged.emit()
            first = self.index(changed_rows[0], 0)
            last = self.index(changed_rows[-1], 0)
            self.dataChanged.emit(first, last, [self.SelectedRole])

    def set_error(self, job_id: str, report_id: str, details: str = "") -> None:
        row = self._row_by_id.get(str(job_id))
        if row is not None:
            if self._items[row]["errorId"] == str(report_id) and self._items[row].get("errorDetails", "") == details:
                return
            self._items[row]["errorId"] = str(report_id)
            self._items[row]["errorDetails"] = details
            index = self.index(row, 0)
            self.dataChanged.emit(index, index, [self.ErrorIdRole])

    def error_details(self, job_id: str) -> str:
        row = self._row_by_id.get(str(job_id))
        return self._items[row].get("errorDetails", "") if row is not None else ""

    def set_status(self, job_id: str, status: str) -> None:
        row = self._row_by_id.get(str(job_id))
        if row is None:
            return

        item = self._items[row]
        if item.get("status") != status:
            delta = int(status in self._removable) - int(item["status"] in self._removable)
            item["status"] = status
            item["_video"].status = status
            self._index_resumable(item)
            if status == "downloading":
                # Once bytes can be written, the resolution belongs to this checkpoint.
                item["qualityOverride"] = item["selectedQuality"] or None
            if delta:
                self._removable_count += delta
                if delta < 0:
                    self.set_selected(job_id, False)
                self.removableCountChanged.emit()
            idx = self.index(row, 0)
            if delta > 0:
                default = app_settings.mappings_quality.get(app_settings.quality, "best")
                self._apply_preference(row, default, self.has_premium_access())
            self.dataChanged.emit(idx, idx, [self.StatusRole])

    def update_progress(self, job_id: str, progress: float) -> None:
        row = self._row_by_id.get(str(job_id))
        if row is None:
            return

        item = self._items[row]
        if item["progress"] != progress:  # Avoid redundant QML repaints
            item["progress"] = progress
            idx = self.index(row, 0)
            self.dataChanged.emit(idx, idx, [self.ProgressRole])


class DownloadManager(QObject):
    """Registry and lifecycle notifications for queue, history and creator consumers."""

    video_added = Signal(VideoObject)
    video_updated = Signal(VideoObject)
    video_removed = Signal(str)

    def __init__(self, model: DownloadListModel | None = None):
        super().__init__()
        self._model = model
        self.output_targets = OutputTargets()
        self._videos: dict[str, VideoObject] = {}

    def add_video(self, video: VideoObject) -> None:
        self.restore_video(video)
        self.video_added.emit(video)

    def restore_video(self, video: VideoObject) -> None:
        """Reattach an existing queue entry without recording another discovery."""
        job = _job_id(video)
        if job in self._videos or (self._model is not None and self._model.get_video(job) is not None):
            raise ValueError("Duplicate download job ID")
        self._videos[job] = video

    def update_status(self, identifier: str, new_status: str) -> None:
        """Publish durable transitions to history without publishing each progress phase."""
        if video := self._videos.get(identifier):
            if self._model is not None:
                self._model.set_status(identifier, new_status)
            else:
                video.status = new_status
            self.video_updated.emit(video)

    def remove_video(self, identifier: str) -> None:
        if self._videos.pop(identifier, None) is not None:
            self.video_removed.emit(identifier)

    def get_video(self, identifier: str) -> VideoObject | None:
        return self._videos.get(identifier)
