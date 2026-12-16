import asyncio
import inspect
import io
import os
import shutil
import zipfile
from collections.abc import Awaitable, Callable
from pathlib import Path

import flet as ft
import numpy as np
import tifffile
from PIL import Image as PILImage

os.environ.setdefault("FLET_SECRET_KEY", os.urandom(12).hex())

APP_TITLE = "MICHe Lab's Vascular Analysis Tool"
REPO_URL = "https://github.com/SimonOlivierPhilibert/VAT"
BORDER_RADIUS = 20
TILE_SIZE = 128
DEFAULT_PREVIEW_VALUE = 63
BRUSH_RADII = [1, 2, 3, 4, 5, 10, 20, 30, 50, 75, 100]
ALLOWED_UPLOAD_EXTENSIONS = ["tif", "tiff", "zip"]
TIF_EXTENSIONS = {".tif", ".tiff"}
RAW_TIF_FILENAME = "raw.tif"
PREVIEW_FILENAME = "preview.png"
ZSCORE_MIN = -3.0
ZSCORE_MAX = 3.0
ZSCORE_DIVISIONS = 60


def get_storage_dir() -> Path:
    """Return the root app storage directory."""
    return Path(os.getenv("FLET_APP_STORAGE_DATA", "./"))


def _read_tif_frames(tif_path: Path) -> tuple[np.ndarray, str]:
    """Read all frames from a TIFF file along with inferred axis labels."""
    with tifffile.TiffFile(tif_path) as tif:
        series = tif.series[0]
        if len(tif.series) == 1:
            return series.asarray(), series.axes
        data = tifffile.imread(tif_path, key=slice(None))
        axes = f"Q{series.axes}" if data.ndim == len(series.axes) + 1 else series.axes
        return data, axes


def load_tif_frames(tif_path: Path) -> np.ndarray:
    """Load a TIFF file normalized to shape (N, H, W) or (N, H, W, C)."""
    data, axes = _read_tif_frames(tif_path)

    if len(axes) == data.ndim:
        spatial_order = [ax for ax in ("Y", "X", "S") if ax in axes]
        frame_indices = [i for i, ax in enumerate(axes) if ax not in ("Y", "X", "S")]
        target_indices = frame_indices + [axes.index(ax) for ax in spatial_order]
        reordered = np.moveaxis(data, target_indices, range(data.ndim))
        spatial_shape = reordered.shape[len(frame_indices) :]
        num_frames = int(np.prod(reordered.shape[: len(frame_indices)])) if frame_indices else 1
        frames = reordered.reshape((num_frames, *spatial_shape))
    elif data.ndim == 2 or (data.ndim == 3 and data.shape[2] in (3, 4)):
        frames = data[np.newaxis, ...]
    elif data.ndim == 3:
        frames = data
    elif data.shape[-1] in (3, 4):
        frames = data.reshape((-1, *data.shape[-3:]))
    else:
        frames = data.reshape((-1, *data.shape[-2:]))

    if frames.ndim == 4:
        if frames.shape[3] == 1:
            frames = frames[:, :, :, 0]
        elif frames.shape[3] > 3:
            frames = frames[:, :, :, :3]
    return frames


def create_tif_preview(
    tif_path: Path,
    preview_path: Path,
    size: int = TILE_SIZE,
) -> np.ndarray:
    """Compute a downscaled mean-frame RGB preview from a TIFF and save it as PNG."""
    frames = load_tif_frames(tif_path)
    mean_frame = frames.mean(axis=0, dtype=np.float64)

    arr_min = float(mean_frame.min())
    arr_max = float(mean_frame.max())
    if arr_max > arr_min:
        normalized = ((mean_frame - arr_min) / (arr_max - arr_min) * 255.0).astype(
            np.uint8
        )
    else:
        normalized = np.zeros(mean_frame.shape, dtype=np.uint8)

    image = PILImage.fromarray(normalized).convert("RGB")
    image = image.resize((size, size), PILImage.Resampling.BILINEAR)
    image.save(preview_path, format="PNG")
    return np.asarray(image, dtype=np.uint8)


def save_tif_project(
    uploaded_path: Path,
    project_dir: Path,
    size: int = TILE_SIZE,
) -> np.ndarray:
    """Move an uploaded TIFF as raw.tif into project_dir and generate preview.png."""
    project_dir.mkdir(parents=True, exist_ok=True)
    tif_dest = project_dir / RAW_TIF_FILENAME
    tif_dest.unlink(missing_ok=True)
    try:
        shutil.move(str(uploaded_path), str(tif_dest))
    finally:
        uploaded_path.unlink(missing_ok=True)
    preview_path = project_dir / PREVIEW_FILENAME
    return create_tif_preview(tif_dest, preview_path, size=size)


def normalize_frame_zscore(
    frame: np.ndarray,
    z_min: float,
    z_max: float,
) -> np.ndarray:
    """Normalize a single frame by its z-score clipped to [z_min, z_max] as RGB uint8."""
    arr = frame.astype(np.float64, copy=False)
    if arr.ndim == 3 and arr.shape[2] == 1:
        arr = arr[:, :, 0]
    elif arr.ndim == 3 and arr.shape[2] > 3:
        arr = arr[:, :, :3]

    mean = float(arr.mean())
    std = float(arr.std())
    z_scores = (arr - mean) / std if std > 0.0 else np.zeros_like(arr, dtype=np.float64)

    if z_max > z_min:
        scaled = np.clip((z_scores - z_min) / (z_max - z_min), 0.0, 1.0)
        u8 = (scaled * 255.0).astype(np.uint8)
    else:
        u8 = np.zeros(arr.shape, dtype=np.uint8)

    if u8.ndim == 2:
        return np.repeat(u8[:, :, np.newaxis], 3, axis=2)
    return np.ascontiguousarray(u8)


def create_project_zip_bytes(project_dir: Path) -> bytes:
    """Compress all files in a project folder into an in-memory .zip archive."""
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, mode="w", compression=zipfile.ZIP_DEFLATED) as archive:
        for file_path in sorted(project_dir.rglob("*")):
            if file_path.is_file():
                archive.write(file_path, arcname=file_path.relative_to(project_dir))
    return buffer.getvalue()


def panel_container(
    content: ft.Control,
    *,
    expand: bool = False,
    padding: int | None = None,
) -> ft.Container:
    """Create a styled panel container matching the app theme."""
    return ft.Container(
        expand=expand,
        padding=padding,
        border_radius=BORDER_RADIUS,
        bgcolor=ft.Colors.SHADOW,
        content=content,
    )


def create_image_viewer(
    min_scale: float = 1,
    max_scale: float = 10,
) -> tuple[ft.InteractiveViewer, ft.RawImage]:
    """Create an InteractiveViewer wrapping a RawImage display."""
    raw_image = ft.RawImage(
        fit=ft.BoxFit.CONTAIN,
        filter_quality=ft.FilterQuality.NONE,
    )
    viewer = ft.InteractiveViewer(
        aspect_ratio=None,
        expand=True,
        min_scale=min_scale,
        max_scale=max_scale,
        content=raw_image,
    )
    return viewer, raw_image


def update_slider_label(
    e: ft.Event[ft.Slider],
    values: list[int] | None = None,
) -> None:
    """Update a slider's tooltip label from its current value or lookup table."""
    raw_value = 0.0 if e.control.value is None else float(e.control.value)
    index = int(round(raw_value))
    if values is not None:
        clamped_index = max(0, min(index, len(values) - 1))
        e.control.label = str(values[clamped_index])
    else:
        e.control.label = str(index)


def _safe_update(control: ft.Control) -> None:
    """Update a control only when it is already attached to a page."""
    try:
        control.update()
    except RuntimeError:
        pass


class Project:
    """UI tile and state representation for an uploaded vascular project."""

    def __init__(
        self,
        name: str,
        on_delete: Callable[[str], Awaitable[None] | None] | None = None,
        on_open: Callable[["Project"], Awaitable[None] | None] | None = None,
        on_select_change: Callable[[], None] | None = None,
    ) -> None:
        self.name = name
        self.selected = False
        self.uploaded = False
        self.is_opened = False
        self.directory: Path | None = None
        self.preview: np.ndarray | None = None
        self._on_open = on_open
        self._on_delete = on_delete
        self._on_select_change = on_select_change

        self.preview_image = ft.RawImage(
            height=TILE_SIZE,
            width=TILE_SIZE,
            fit=ft.BoxFit.FILL,
            filter_quality=ft.FilterQuality.NONE,
        )
        self.title_text = ft.Text(
            value=self.name,
            color=ft.Colors.WHITE,
        )
        self.open_button = ft.IconButton(
            icon=ft.Icons.LAUNCH,
            icon_color=ft.Colors.WHITE,
            on_click=self._handle_open_click if on_open else None,
        )
        self.close_button = ft.IconButton(
            icon=ft.Icons.CLEAR,
            icon_color=ft.Colors.WHITE,
            on_click=self._handle_close_click if on_delete else None,
        )
        self.progress_ring = ft.ProgressRing(
            value=0.0,
            height=50,
            width=50,
            stroke_width=5,
        )
        self.selection_border = ft.Container(
            visible=False,
            expand=True,
            border_radius=BORDER_RADIUS,
            border=ft.Border.all(width=3, color=ft.Colors.PRIMARY),
            ignore_interactions=True,
        )

        self.tile = ft.Stack(
            width=TILE_SIZE,
            height=TILE_SIZE,
            controls=[
                ft.Container(
                    expand=True,
                    content=self.preview_image,
                    border_radius=BORDER_RADIUS,
                    on_click=self.toggle_selection,
                ),
                self.selection_border,
                ft.Container(
                    alignment=ft.Alignment.CENTER,
                    content=self.progress_ring,
                    ignore_interactions=True,
                ),
                ft.Container(
                    top=0,
                    left=0,
                    content=self.open_button,
                ),
                ft.Container(
                    top=0,
                    right=0,
                    content=self.close_button,
                ),
                ft.Container(
                    alignment=ft.Alignment.BOTTOM_CENTER,
                    content=self.title_text,
                    ignore_interactions=True,
                    padding=5,
                ),
            ],
        )

    def __eq__(self, other: object) -> bool:
        if isinstance(other, Project):
            return self.name == other.name
        if isinstance(other, str):
            return self.name == other
        return NotImplemented

    async def _handle_open_click(self, _: ft.Event[ft.IconButton]) -> None:
        if self._on_open is not None:
            result = self._on_open(self)
            if inspect.isawaitable(result):
                await result

    async def _handle_close_click(self, _: ft.Event[ft.IconButton]) -> None:
        if self._on_delete is not None:
            result = self._on_delete(self.name)
            if inspect.isawaitable(result):
                await result

    def set_selected(self, selected: bool, *, notify: bool = False) -> None:
        """Set selection state and update the tile highlight border."""
        self.selected = selected
        self.selection_border.visible = selected
        if notify and self._on_select_change is not None:
            self._on_select_change()

    def set_opened(self, opened: bool) -> None:
        """Update the open button icon to indicate whether this project is open."""
        self.is_opened = opened
        self.open_button.icon = ft.Icons.VISIBILITY if opened else ft.Icons.LAUNCH

    def toggle_selection(self, _: ft.Event[ft.Container] | None = None) -> None:
        """Toggle selection state of this project tile."""
        self.set_selected(not self.selected, notify=True)

    def update_progress(self, value: float | None) -> None:
        """Update the upload progress ring value."""
        progress = 0.0 if value is None else float(value)
        self.progress_ring.value = progress

    def complete_upload(self) -> None:
        """Mark upload as finished, hide progress ring, and select the tile."""
        self.uploaded = True
        self.progress_ring.visible = False
        self.set_selected(True, notify=True)

    async def update_preview(self, array: np.ndarray | None = None) -> None:
        """Render a preview image or a solid placeholder if none is provided."""
        self.preview = (
            np.full((TILE_SIZE, TILE_SIZE, 3), DEFAULT_PREVIEW_VALUE, dtype="uint8")
            if array is None
            else array
        )
        await self.preview_image.render(self.preview, premultiplied=True)


class Projects:
    """Collection of projects displayed in a responsive scrollable grid."""

    def __init__(
        self,
        on_open: Callable[[Project], Awaitable[None] | None] | None = None,
        on_select_change: Callable[[], None] | None = None,
        on_delete: Callable[[Project], None] | None = None,
    ) -> None:
        self._items: dict[str, Project] = {}
        self._on_open = on_open
        self._on_select_change = on_select_change
        self._on_delete = on_delete
        self.grid = ft.Row(
            wrap=True,
            spacing=5,
            run_spacing=5,
            controls=[],
        )
        self.gui = ft.Container(
            expand=True,
            visible=False,
            content=ft.Column(
                expand=True,
                scroll=ft.ScrollMode.AUTO,
                controls=[self.grid],
            ),
        )

    def __len__(self) -> int:
        return len(self._items)

    def __contains__(self, name: object) -> bool:
        return isinstance(name, str) and name in self._items

    def __getitem__(self, name: str) -> Project:
        return self._items[name]

    def values(self) -> list[Project]:
        """Return all registered projects in insertion order."""
        return list(self._items.values())

    def add(self, name: str) -> Project:
        """Create and register a new project by unique name."""
        if name in self._items:
            raise ValueError(f"{name} already exists")
        project = Project(
            name,
            on_delete=self.delete,
            on_open=self._on_open,
            on_select_change=self._on_select_change,
        )
        self._items[name] = project
        self.update()
        return project

    def delete(self, name: str) -> None:
        """Remove a project by name, delete its folder on disk, and refresh the grid."""
        if name not in self._items:
            raise ValueError(f"{name} doesn't exist")
        removed = self._items.pop(name)
        if self._on_delete is not None:
            self._on_delete(removed)
        storage_root = get_storage_dir().resolve()
        project_dir = (removed.directory or (storage_root / removed.name)).resolve()
        if project_dir.parent == storage_root and project_dir.is_dir():
            shutil.rmtree(project_dir, ignore_errors=True)
        self.update()
        if self._on_select_change is not None:
            self._on_select_change()

    def update(self) -> None:
        """Synchronize the grid controls with the current projects."""
        self.grid.controls = [project.tile for project in self._items.values()]
        self.gui.visible = len(self._items) > 0
        _safe_update(self.gui)


class SidebarPanel:
    """Sidebar panel managing project uploads, batch actions, and tiles."""

    def __init__(
        self,
        page: ft.Page,
        on_open_project: Callable[[Project], Awaitable[None]] | None = None,
        on_upload_complete: Callable[[Project], Awaitable[None]] | None = None,
        on_project_deleted: Callable[[Project], None] | None = None,
        on_projects_changed: Callable[[], None] | None = None,
    ) -> None:
        self.page = page
        self._on_upload_complete = on_upload_complete
        self._on_projects_changed = on_projects_changed
        self.projects = Projects(
            on_open=on_open_project,
            on_select_change=self._sync_selection_controls,
            on_delete=on_project_deleted,
        )
        self.picker = ft.FilePicker(
            on_result=self._handle_pick_result,
            on_upload=self._handle_upload_progress,
        )
        self.page.services.append(self.picker)

        self.import_button = ft.Button(
            content="Upload Projects",
            icon=ft.Icons.UPLOAD,
            action=ft.PickFiles(
                file_picker=self.picker,
                allow_multiple=True,
                file_type=ft.FilePickerFileType.CUSTOM,
                allowed_extensions=ALLOWED_UPLOAD_EXTENSIONS,
            ),
        )
        self.remove_button = ft.Button(
            content="Remove Projects",
            icon=ft.Icons.DELETE,
            visible=False,
            on_click=self._handle_remove_selected,
        )
        self.export_button = ft.Button(
            content="Download Projects",
            icon=ft.Icons.DOWNLOAD,
            visible=False,
            on_click=self._handle_download_selected,
        )
        self.segmentation_button = ft.Button(
            content="Segmentation",
            icon=ft.Icons.BROKEN_IMAGE_OUTLINED,
        )
        self.graph_button = ft.Button(
            content="Graph",
            icon=ft.Icons.SHARE,
        )
        self.figure_button = ft.Button(
            content="Figure",
            icon=ft.Icons.VIEW_IN_AR,
        )
        self.select_all_checkbox = ft.Checkbox(
            label="Select all",
            value=False,
            tristate=True,
            visible=False,
            on_change=self._handle_select_all,
        )
        self.actions_row = ft.Row(
            visible=False,
            controls=[
                self.segmentation_button,
                self.graph_button,
                self.figure_button,
            ],
        )

        self.layout = ft.Column(
            expand=True,
            controls=[
                panel_container(
                    expand=True,
                    padding=10,
                    content=ft.Column(
                        intrinsic_width=True,
                        alignment=ft.MainAxisAlignment.START,
                        horizontal_alignment=ft.CrossAxisAlignment.START,
                        controls=[
                            ft.Row(
                                controls=[
                                    self.import_button,
                                    self.remove_button,
                                    self.export_button,
                                ],
                            ),
                            self.actions_row,
                            self.select_all_checkbox,
                            self.projects.gui,
                        ],
                    ),
                ),
            ],
        )

    def _sync_selection_controls(self) -> None:
        all_projects = self.projects.values()
        total = len(all_projects)
        selected_count = sum(1 for project in all_projects if project.selected)
        has_projects = total > 0
        has_selection = selected_count > 0

        self.select_all_checkbox.visible = has_projects
        if not has_projects or selected_count == 0:
            self.select_all_checkbox.value = False
        elif selected_count == total:
            self.select_all_checkbox.value = True
        else:
            self.select_all_checkbox.value = None

        self.remove_button.visible = has_selection
        self.export_button.visible = has_selection
        self.actions_row.visible = has_selection

        if self._on_projects_changed is not None:
            self._on_projects_changed()

    def _handle_select_all(self, _: ft.Event[ft.Checkbox]) -> None:
        all_projects = self.projects.values()
        if not all_projects:
            self.select_all_checkbox.value = False
            return
        target_selected = not all(project.selected for project in all_projects)
        for project in all_projects:
            project.set_selected(target_selected)
        self._sync_selection_controls()

    def _handle_remove_selected(self, _: ft.Event[ft.Button]) -> None:
        selected_names = [
            project.name for project in self.projects.values() if project.selected
        ]
        for name in selected_names:
            self.projects.delete(name)

    async def _handle_download_selected(self, _: ft.Event[ft.Button]) -> None:
        selected_projects = [
            project
            for project in self.projects.values()
            if project.selected
            and project.directory is not None
            and project.directory.exists()
        ]
        for project in selected_projects:
            zip_bytes = await asyncio.to_thread(
                create_project_zip_bytes, project.directory
            )
            await self.picker.save_file(
                dialog_title=f"Save {project.name}",
                file_name=f"{project.name}.zip",
                file_type=ft.FilePickerFileType.CUSTOM,
                allowed_extensions=["zip"],
                src_bytes=zip_bytes,
            )

    async def _handle_pick_result(self, e: ft.FilePickerResultEvent) -> None:
        if not e.files:
            return

        upload_files: list[ft.FilePickerUploadFile] = []
        for file in e.files:
            name = Path(file.name).stem
            try:
                project = self.projects.add(name)
            except ValueError:
                continue
            await project.update_preview()
            upload_files.append(
                ft.FilePickerUploadFile(
                    name=file.name,
                    upload_url=self.page.get_upload_url(
                        file_name=file.name,
                        expires=600,
                    ),
                )
            )
        self._sync_selection_controls()
        if upload_files:
            await self.picker.upload(files=upload_files)

    async def _handle_upload_progress(self, e: ft.FilePickerUploadEvent) -> None:
        if e.error:
            return
        file_path = Path(e.file_name)
        name = file_path.stem
        if name not in self.projects:
            return

        project = self.projects[name]
        project.update_progress(e.progress)
        if e.progress is None or e.progress < 1.0 or project.uploaded:
            return
        project.uploaded = True

        storage_dir = get_storage_dir()
        uploaded_path = storage_dir / "uploads" / file_path.name
        if file_path.suffix.lower() in TIF_EXTENSIONS and uploaded_path.exists():
            project_dir = storage_dir / name
            preview = await asyncio.to_thread(
                save_tif_project, uploaded_path, project_dir
            )
            project.directory = project_dir
            await project.update_preview(preview)
        else:
            uploaded_path.unlink(missing_ok=True)

        project.complete_upload()
        if self._on_upload_complete is not None:
            await self._on_upload_complete(project)


class EditorPanel:
    """2D slice editor panel with contrast, brush, mode, and frame controls."""

    def __init__(self) -> None:
        self._frames: np.ndarray | None = None

        self.image_contrast = ft.RangeSlider(
            min=ZSCORE_MIN,
            max=ZSCORE_MAX,
            start_value=ZSCORE_MIN,
            end_value=ZSCORE_MAX,
            divisions=ZSCORE_DIVISIONS,
            round=1,
            label="{value}",
            on_change=self._handle_render_change,
            expand=True,
        )
        self.brush_radius = ft.Slider(
            value=0,
            min=0,
            max=len(BRUSH_RADII) - 1,
            divisions=len(BRUSH_RADII) - 1,
            label=str(BRUSH_RADII[0]),
            on_change=lambda e: update_slider_label(e, BRUSH_RADII),
            expand=True,
        )
        self.clear_layer = ft.IconButton(
            icon=ft.Icons.CLEAR,
            tooltip=ft.Tooltip(message="Clear active layer"),
        )
        self.clear_all = ft.IconButton(
            icon=ft.Icons.DELETE_SWEEP,
            tooltip=ft.Tooltip(message="Clear all layers"),
        )
        self.mode = ft.SegmentedButton(
            selected=["retouch"],
            show_selected_icon=False,
            segments=[
                ft.Segment(
                    value="retouch",
                    icon=ft.Icons.AUTO_AWESOME,
                    label="Retouch",
                ),
                ft.Segment(
                    value="scribble",
                    icon=ft.Icons.GESTURE,
                    label="Scribble",
                ),
            ],
        )
        self.tool = ft.SegmentedButton(
            selected=["move"],
            show_selected_icon=False,
            segments=[
                ft.Segment(
                    value="move",
                    icon=ft.Icons.PAN_TOOL,
                    label="Pan",
                ),
                ft.Segment(
                    value="edit",
                    icon=ft.Icons.BRUSH,
                    label="Draw",
                ),
            ],
        )
        self.frame = ft.Slider(
            value=0,
            min=0,
            max=1,
            divisions=1,
            label="0",
            disabled=True,
            on_change=self._handle_frame_change,
        )
        self.viewer, self.raw_image = create_image_viewer()

        toolbar = panel_container(
            padding=10,
            content=ft.Column(
                intrinsic_width=True,
                alignment=ft.MainAxisAlignment.START,
                horizontal_alignment=ft.CrossAxisAlignment.CENTER,
                controls=[
                    ft.Row(
                        alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
                        controls=[
                            self._labeled_slider("Image Contrast", self.image_contrast),
                            self._labeled_slider("Brush Radius", self.brush_radius),
                        ],
                    ),
                    ft.Row(
                        alignment=ft.MainAxisAlignment.CENTER,
                        controls=[
                            self.mode,
                            self.tool,
                            self.clear_layer,
                            self.clear_all,
                        ],
                    ),
                ],
            ),
        )

        canvas = panel_container(
            expand=True,
            content=ft.Column(
                spacing=0,
                controls=[
                    ft.Row(expand=True, controls=[self.viewer]),
                    self.frame,
                ],
            ),
        )

        self.layout = ft.Column(
            expand=True,
            visible=False,
            horizontal_alignment=ft.CrossAxisAlignment.CENTER,
            controls=[toolbar, canvas],
        )

    @staticmethod
    def _labeled_slider(label: str, slider: ft.Control) -> ft.Column:
        return ft.Column(
            expand=True,
            spacing=0,
            horizontal_alignment=ft.CrossAxisAlignment.CENTER,
            controls=[
                ft.Text(value=label),
                slider,
            ],
        )

    def clear(self) -> None:
        """Clear loaded frames from memory and reset the frame slider."""
        self._frames = None
        self.frame.min = 0
        self.frame.max = 1
        self.frame.divisions = 1
        self.frame.value = 0
        self.frame.label = "0"
        self.frame.disabled = True

    async def load_frames(self, frames: np.ndarray) -> None:
        """Load frames into the editor, configure the frame slider, and show frame 0."""
        self._frames = frames
        num_frames = frames.shape[0]
        self.frame.min = 0
        self.frame.value = 0
        self.frame.label = "0"
        if num_frames > 1:
            self.frame.max = num_frames - 1
            self.frame.divisions = num_frames - 1
            self.frame.disabled = False
        else:
            self.frame.max = 1
            self.frame.divisions = 1
            self.frame.disabled = True
        _safe_update(self.frame)
        await self.render_current_frame()

    async def render_current_frame(self) -> None:
        """Normalize the active frame via z-score contrast bounds and render it."""
        if self._frames is None or not self.layout.visible:
            return
        index = max(0, min(int(round(self.frame.value or 0)), self._frames.shape[0] - 1))
        z_min = float(self.image_contrast.start_value)
        z_max = float(self.image_contrast.end_value)
        rgb = normalize_frame_zscore(self._frames[index], z_min, z_max)
        await self.raw_image.render(rgb, premultiplied=True)

    async def _handle_frame_change(self, e: ft.Event[ft.Slider]) -> None:
        update_slider_label(e)
        await self.render_current_frame()

    async def _handle_render_change(self, _: ft.Event[ft.RangeSlider]) -> None:
        await self.render_current_frame()


class ViewerPanel:
    """3D viewer panel with graph extraction and reload controls."""

    def __init__(self) -> None:
        self.graph_button = ft.Button(
            content="Extract Graph",
            icon=ft.Icons.SHARE,
        )
        self.refresh_button = ft.Button(
            content="Reload Figure",
            icon=ft.Icons.SYNC,
        )
        self.viewer, self.raw_image = create_image_viewer()

        toolbar = panel_container(
            padding=10,
            content=ft.Row(
                tight=True,
                alignment=ft.MainAxisAlignment.CENTER,
                controls=[
                    self.graph_button,
                    self.refresh_button,
                ],
            ),
        )

        canvas = panel_container(
            expand=True,
            content=ft.Row(expand=True, controls=[self.viewer]),
        )

        self.layout = ft.Column(
            expand=True,
            visible=False,
            horizontal_alignment=ft.CrossAxisAlignment.CENTER,
            controls=[toolbar, canvas],
        )


class VatApp:
    """Top-level coordinator for the Vascular Analysis Tool interface."""

    def __init__(self, page: ft.Page) -> None:
        self.page = page
        self.opened_project: Project | None = None

        self.sidebar = SidebarPanel(
            page,
            on_open_project=self.open_project,
            on_upload_complete=self._handle_auto_open,
            on_project_deleted=self._handle_project_deleted,
            on_projects_changed=self._sync_workspace_visibility,
        )
        self.editor = EditorPanel()
        self.viewer = ViewerPanel()

        self.sidebar_switch = ft.TextButton(
            content="Projects",
            icon=ft.Icons.UNFOLD_LESS,
            on_click=self._toggle_sidebar,
        )
        self.opened_project_text = ft.Text(value="", visible=False)
        self.opened_project_divider = ft.VerticalDivider(visible=False)
        self.editor_switch = ft.Switch(
            value=True,
            visible=False,
            on_change=self._toggle_editor,
            label_position=ft.LabelPosition.LEFT,
            label=ft.Row(
                controls=[
                    ft.Icon(ft.Icons.LAYERS),
                    ft.Text("2D Editor  "),
                ],
            ),
        )
        self.editor_divider = ft.VerticalDivider(visible=False)
        self.viewer_switch = ft.Switch(
            value=True,
            visible=False,
            on_change=self._toggle_viewer,
            label_position=ft.LabelPosition.LEFT,
            label=ft.Row(
                controls=[
                    ft.Icon(ft.Icons.VIEW_IN_AR),
                    ft.Text("3D Viewer  "),
                ],
            ),
        )
        self.viewer_divider = ft.VerticalDivider(visible=False)
        self.repo_button = ft.Button(
            content="Github Repository",
            icon=ft.Icons.OPEN_IN_NEW,
            action=ft.OpenUrl(url=REPO_URL),
        )

        self.page.title = APP_TITLE
        self.page.theme = ft.Theme(color_scheme_seed=ft.Colors.GREEN)
        self.page.theme_mode = ft.ThemeMode.DARK
        self.page.appbar = ft.AppBar(
            leading=None,
            leading_width=0,
            automatically_imply_leading=False,
            title=ft.Text(self.page.title),
            actions=[
                self.opened_project_text,
                self.opened_project_divider,
                self.editor_switch,
                self.editor_divider,
                self.viewer_switch,
                self.viewer_divider,
                self.repo_button,
            ],
            actions_padding=10,
            bgcolor=ft.Colors.SHADOW,
            elevation_on_scroll=0,
        )

        self.views = ft.Row(
            spacing=20,
            expand=True,
            controls=[
                self.sidebar.layout,
                self.editor.layout,
                self.viewer.layout,
            ],
        )

    async def _handle_auto_open(self, project: Project) -> None:
        if self.opened_project is None:
            await self.open_project(project)

    def _handle_project_deleted(self, project: Project) -> None:
        if self.opened_project is project:
            self.opened_project = None
            self.editor.clear()

    def _sync_workspace_visibility(self) -> None:
        has_projects = len(self.sidebar.projects) > 0
        has_opened = self.opened_project is not None

        if has_projects:
            self.page.appbar.leading = self.sidebar_switch
            self.page.appbar.leading_width = 120
            self.editor_switch.visible = True
            self.editor_divider.visible = True
            self.viewer_switch.visible = True
            self.viewer_divider.visible = True
            self.editor.layout.visible = bool(self.editor_switch.value)
            self.viewer.layout.visible = bool(self.viewer_switch.value)
        else:
            self.page.appbar.leading = None
            self.page.appbar.leading_width = 0
            self.sidebar.layout.visible = True
            self.sidebar_switch.icon = ft.Icons.UNFOLD_LESS
            self.editor_switch.visible = False
            self.editor_divider.visible = False
            self.viewer_switch.visible = False
            self.viewer_divider.visible = False
            self.editor.layout.visible = False
            self.viewer.layout.visible = False

        self.opened_project_text.value = (
            self.opened_project.name if has_opened else ""
        )
        self.opened_project_text.visible = has_opened
        self.opened_project_divider.visible = has_opened
        _safe_update(self.page.appbar)
        _safe_update(self.views)

    async def open_project(self, project: Project) -> None:
        """Clear the previous opened project from memory and load the selected project."""
        # If trying to open the same project, do nothing
        if self.opened_project is project:
            return
            
        # Validate project before clearing anything
        if project.directory is None:
            self._sync_workspace_visibility()
            return

        tif_path = project.directory / RAW_TIF_FILENAME
        if not tif_path.exists():
            self._sync_workspace_visibility()
            return

        # Only clear and set new project after validation
        if self.opened_project is not None:
            self.opened_project.set_opened(False)
        self.editor.clear()

        frames = await asyncio.to_thread(load_tif_frames, tif_path)
        project.set_opened(True)
        self.opened_project = project
        self._sync_workspace_visibility()
        _safe_update(self.page)
        await asyncio.sleep(0)
        await self.editor.load_frames(frames)

    def _toggle_sidebar(self, _: ft.Event[ft.TextButton] | None = None) -> None:
        self.sidebar.layout.visible = not self.sidebar.layout.visible
        self.sidebar_switch.icon = (
            ft.Icons.UNFOLD_LESS
            if self.sidebar.layout.visible
            else ft.Icons.UNFOLD_MORE
        )

    async def _toggle_editor(self, e: ft.Event[ft.Switch]) -> None:
        enabled = bool(e.control.value)
        self.viewer_switch.disabled = not enabled
        self.editor.layout.visible = enabled
        if enabled:
            _safe_update(self.editor.layout)
            await asyncio.sleep(0)
            await self.editor.render_current_frame()

    def _toggle_viewer(self, e: ft.Event[ft.Switch]) -> None:
        enabled = bool(e.control.value)
        self.editor_switch.disabled = not enabled
        self.viewer.layout.visible = enabled

    def mount(self) -> None:
        """Attach the main layout to the page."""
        self.page.add(self.views)


async def main(page: ft.Page) -> None:
    """Application entry point for Flet."""
    app = VatApp(page)
    app.mount()


if __name__ == "__main__":
    data_dir = get_storage_dir()
    ft.run(main, upload_dir=data_dir / "uploads", assets_dir=data_dir)
