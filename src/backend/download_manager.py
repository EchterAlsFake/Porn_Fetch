from PySide6.QtCore import Property, QAbstractListModel, QModelIndex, QObject, Qt, Signal

from src.backend.config import app_settings
from src.shared.media import VideoFilters as VideoFilters
from src.shared.media import (
    VideoObject,
    quality_requires_premium,
    select_allowed_quality,
)


class SessionDownloadModel(QAbstractListModel):
    """Small session snapshots, independent of queue removal and persistent history."""

    _fields = ("jobId", "title", "author", "selectedQuality", "progress", "status")
    _roles = _fields + ("attached", "filename")

    def __init__(self, source):
        super().__init__(source)
        self._source = source
        self._items = []
        self._active_rows: dict[str, int] = {}
        source.dataChanged.connect(self._record_changes)
        source.rowsAboutToBeRemoved.connect(self._detach_rows)

    def roleNames(self):
        return {Qt.ItemDataRole.UserRole + index + 1: field.encode()
                for index, field in enumerate(self._roles)}

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self._items)

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        field_index = role - Qt.ItemDataRole.UserRole - 1
        if index.isValid() and 0 <= index.row() < len(self._items) and 0 <= field_index < len(self._roles):
            return self._items[index.row()][self._roles[field_index]]
        return None

    def _record_changes(self, first, last, _roles):
        for source_row in range(first.row(), last.row() + 1):
            item = self._source._items[source_row]
            job_id = item["jobId"]
            row = self._active_rows.get(job_id)
            snapshot = {field: item[field] for field in self._fields}
            snapshot["attached"] = True
            snapshot["filename"] = item.get("filename", "")
            if item.get("skipped"):
                snapshot["status"] = "skipped"
            if row is None:
                # Prepared links and restored paused rows are not session downloads
                # until the user starts them. Retries keep their original entry.
                if item["status"] not in {"queued", "waiting", "downloading"}:
                    continue
                row = len(self._items)
                self.beginInsertRows(QModelIndex(), row, row)
                self._items.append(snapshot)
                self._active_rows[job_id] = row
                self.endInsertRows()
            elif self._items[row] != snapshot:
                self._items[row] = snapshot
                index = self.index(row, 0)
                self.dataChanged.emit(index, index, [])

    def _detach_rows(self, _parent, first, last):
        for item in self._source._items[first:last + 1]:
            row = self._active_rows.pop(item["jobId"], None)
            if row is not None:
                item["_session_row"] = row
                self._items[row]["attached"] = False
                index = self.index(row, 0)
                self.dataChanged.emit(index, index, [])

    def reattach(self, item):
        row = item.pop("_session_row", None)
        if row is not None:
            self._active_rows[item["jobId"]] = row
            self._items[row]["attached"] = True
            index = self.index(row, 0)
            self.dataChanged.emit(index, index, [])


class DownloadListModel(QAbstractListModel):
    selectedCountChanged = Signal()
    removableCountChanged = Signal()

    _removable = {"pending", "cancelled", "failed"}

    @Property(int, notify=removableCountChanged)
    def removableCount(self):
        return self._removable_count

    @Property(int, notify=selectedCountChanged)
    def selectedCount(self):
        return self._selected_count

    # The roles define the data source, so QML knows what to ask for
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

    def __init__(self, parent=None, premium_access=None):
        super().__init__(parent)
        self._items = []
        self._selected_count = 0
        self._removable_count = 0
        self._row_by_id: dict[str, int] = {}  # O(1) row lookup cache because why not optimizing for nanoseconds xD
        self._premium_access = premium_access or (lambda: False) # The function which checks if user has premium access
        self.session_history = SessionDownloadModel(self)
        self.rowsInserted.connect(lambda *_: self.removableCountChanged.emit())
        self.rowsRemoved.connect(lambda *_: self.removableCountChanged.emit())
        app_settings.qualityChanged.connect(self.update_all_qualities)
        # if the user changed the preferred quality in settings it will instantly update all rows

    def has_premium_access(self) -> bool:
        return bool(self._premium_access()) # Evaluates the function

    def update_all_qualities(self, new_quality_idx: int) -> None:
        preferred_quality = str(app_settings.mappings_quality.get(new_quality_idx, "best"))
        has_premium = self.has_premium_access()

        for row, item in enumerate(self._items):
            selected_quality = select_allowed_quality(
                preferred_quality,
                item.get("availableQualities", []),
                has_premium,
            )
            if item.get("selectedQuality") != selected_quality:
                item["selectedQuality"] = selected_quality
                item["_video"].selected_quality = selected_quality or None
                idx = self.index(row, 0)
                self.dataChanged.emit(idx, idx, [self.SelectedQualityRole])

    def enforce_quality_access(self) -> None:
        self.update_all_qualities(app_settings.quality)

    def roleNames(self):
        return {
            self.JobIdRole: b"jobId",
            self.TitleRole: b"title",
            self.AuthorRole: b"author",
            self.DurationRole: b"duration",
            self.AvailableQualitiesRole: b"availableQualities",
            self.SelectedQualityRole: b"selectedQuality",
            self.ProgressRole: b"progress",
            self.SelectedRole: b"selected",
            self.StatusRole: b"status",
            self.ErrorIdRole: b"errorId",
            # Creates the role names as bytes, so the underlying C++ Shiboken engine doesn't have to convert
            # this in each call. Looks weird I know, but this is more memory efficient and faster
        }

    def rowCount(self, parent=QModelIndex()):
        return len(self._items) # Returns the total amount of rows

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        "This function returns the actual data for a given role, so the data from the item"
        if not index.isValid() or not (0 <= index.row() < len(self._items)):
            return None # Checks if the requested index even exists, if not, returns None

        item = self._items[index.row()] # Gets the item based on the row index that was requested

        # Returns the data based on the provided role with fallbacks if stuff doesn't exist
        if role == self.JobIdRole:
            return item.get("jobId", "")
        elif role == self.TitleRole:
            return f"{index.row() + 1}) {item.get('title', '')}"
        elif role == self.AuthorRole:
            return item.get("author", "")
        elif role == self.DurationRole:
            return item.get("duration", "")
        elif role == self.AvailableQualitiesRole:
            return item.get("availableQualities", [])
        elif role == self.SelectedQualityRole:
            return item.get("selectedQuality", "")
        elif role == self.ProgressRole:
            return item.get("progress", 0) # Please don't be zero ahh
        elif role == self.SelectedRole:
            return item.get("selected", False)
        elif role == self.StatusRole:
            return item.get("status", "pending")

        elif role == self.ErrorIdRole:
            return item.get("errorId", "")

        return None

    def _display_duration(self, video: VideoObject) -> str:
        metadata = getattr(video, "library_metadata", None)
        if metadata and metadata.media_kind == "image":
            return self.tr("Image")
        return self.tr("%d min") % int(video.length) if video.length is not None else "N/A"

    def add_video(self, video: VideoObject, preferred_quality: str) -> str:
        """Add a prepared media row to the downloads model."""
        selected_quality = select_allowed_quality(
            preferred_quality,
            video.qualities or [],
            self.has_premium_access(),
        ) # Determines the quality just like above
        video.selected_quality = selected_quality or None

        job_id = str(video.identifier or video.video_id or len(self._items)) # Job ID for unique reference of the row
        item_data = {
            "jobId": str(job_id),
            "title": video.title,
            "author": video.author,
            "duration": self._display_duration(video),
            "availableQualities": [str(quality) for quality in video.qualities],
            "selectedQuality": selected_quality,
            "progress": 0,  # Starts at 0%
            "selected": False,
            "status": "pending",
            "errorId": "",
            "_video": video, # Stores the actual data from the video object
        }

        new_row = len(self._items)
        self.beginInsertRows(QModelIndex(), len(self._items), len(self._items)) # Tells Qt to start creating
        self._items.append(item_data)
        self._removable_count += 1 # Puts the tem data into the row
        self._row_by_id[job_id] = new_row
        self.endInsertRows() # Stops creating (QML starts displaying the row here)
        return selected_quality # For verification the actual quality is returned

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
        self._row_by_id = {item["jobId"]: i for i, item in enumerate(self._items)}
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

    def take_prepared(self, job_id, active_jobs):
        rows = [(i, item) for i, item in enumerate(self._items)
                if (not job_id or item["jobId"] == job_id)
                and item["status"] in self._removable and item["jobId"] not in active_jobs]
        for first, items in reversed(self._groups(rows)):
            self._remove_range(first, first + len(items) - 1)
        return rows

    def restore_rows(self, rows):
        for position, items in self._groups(rows):
            position = min(position, len(self._items))
            self.beginInsertRows(QModelIndex(), position, position + len(items) - 1)
            self._items[position:position] = items
            self._selected_count += sum(item["selected"] for item in items)
            self._removable_count += len(items)
            self._row_by_id = {row["jobId"]: n for n, row in enumerate(self._items)}
            self.endInsertRows()
            for item in items:
                self.session_history.reattach(item)
        if self._items:
            self.dataChanged.emit(self.index(0), self.index(len(self._items) - 1), [self.TitleRole])
        self.selectedCountChanged.emit()

    def record_result(self, job_id, filename, skipped):
        item = self._items[self._row_by_id[job_id]]
        item.update(filename=filename, skipped=skipped)

    def set_video_quality(self, job_id: str, new_quality: str) -> bool:
        """This applies a new quality based on the users choice for a given video"""
        row = self._row_by_id.get(job_id)

        if row is None:
            return False

        if quality_requires_premium(new_quality) and not self.has_premium_access():
            return False # aborts if the user doesn't have permission

        item = self._items[row]

        if new_quality not in item.get("availableQualities", []):
            return False

        if item["selectedQuality"] != new_quality:
            item["selectedQuality"] = new_quality
            item["_video"].selected_quality = new_quality

            idx = self.index(row, 0)
            self.dataChanged.emit(idx, idx, [self.SelectedQualityRole])

        return True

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
        self.dataChanged.emit(index, index, [self.TitleRole, self.AuthorRole, self.DurationRole, self.AvailableQualitiesRole])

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
            self._selected_count = self.removableCount if selected else 0
            self.selectedCountChanged.emit()
            first = self.index(changed_rows[0], 0)
            last = self.index(changed_rows[-1], 0)
            self.dataChanged.emit(first, last, [self.SelectedRole])

    def set_error(self, job_id: str, report_id: str, details: str = "") -> None:
        row = self._row_by_id.get(str(job_id))
        if row is not None:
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
            if delta:
                self._removable_count += delta
                if delta < 0:
                    self.set_selected(job_id, False)
                self.removableCountChanged.emit()
            idx = self.index(row, 0)
            self.dataChanged.emit(idx, idx, [self.StatusRole])


    def update_progress(self, job_id: str, progress: int) -> None:
        row = self._row_by_id.get(str(job_id))
        if row is None:
            return

        item = self._items[row]
        if item["progress"] != progress:  # Avoid redundant QML repaints
            item["progress"] = progress
            idx = self.index(row, 0)
            self.dataChanged.emit(idx, idx, [self.ProgressRole])


class DownloadManager(QObject): # Inherit from QObject so we can work with Slots and Signals
    video_added = Signal(VideoObject) # Tells the list model when a new video is there
    video_updated = Signal(VideoObject) # Updates the status for a video
    video_removed = Signal(str) # Removes the row

    def __init__(self):
        super().__init__()
        self._videos: dict[str, VideoObject] = {} # Keeps track of the current videos

    def add_video(self, video: VideoObject) -> None:
        # Notice: This function is connected to the PocketBase bridge using a Signal
        self._videos[video.identifier] = video # Adds a new video using the identifier
        self.video_added.emit(video)

    def restore_video(self, video: VideoObject) -> None:
        """Reattach an existing queue entry without recording another discovery."""
        self._videos[video.identifier] = video

    def update_status(self, identifier: str, new_status):
        # Notice: This function is connected to the PocketBase bridge using a Signal
        if video := self._videos.get(identifier):
            video.status = new_status
            self.video_updated.emit(video)

    def remove_video(self, identifier: str):
        if identifier in self._videos.keys():
            del self._videos[identifier]
            self.video_removed.emit(identifier)

    def get_video(self, identifier: str) -> VideoObject | None:
        if identifier in self._videos:
            return self._videos[identifier]

        return None
