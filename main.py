import asyncio
import os
import shutil
from collections.abc import Callable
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
PREVIEW_FILENAME = "preview.png"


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


def _mean_over_frames(data: np.ndarray, axes: str) -> np.ndarray:
    """Average a TIFF array across all non-spatial frame axes."""
    if len(axes) == data.ndim:
        frame_axes = tuple(i for i, ax in enumerate(axes) if ax not in ("Y", "X", "S"))
        if frame_axes:
            mean_frame = data.mean(axis=frame_axes, dtype=np.float64)
            remaining_axes = "".join(
                ax for i, ax in enumerate(axes) if i not in frame_axes
            )
        else:
            mean_frame = data.astype(np.float64)
            remaining_axes = axes
        if "S" in remaining_axes and mean_frame.ndim == 3:
            s_axis = remaining_axes.index("S")
            if s_axis != 2:
                mean_frame = np.moveaxis(mean_frame, s_axis, 2)
    elif data.ndim >= 3 and not (data.ndim == 3 and data.shape[2] in (3, 4)):
        frame_axes = tuple(range(data.ndim - 2))
        mean_frame = data.mean(axis=frame_axes, dtype=np.float64)
    else:
        mean_frame = data.astype(np.float64)

    if mean_frame.ndim == 3:
        if mean_frame.shape[2] == 1:
            return mean_frame[:, :, 0]
        if mean_frame.shape[2] > 3:
            return mean_frame[:, :, :3]
    return mean_frame


def create_tif_preview(
    tif_path: Path,
    preview_path: Path,
    size: int = TILE_SIZE,
) -> np.ndarray:
    """Compute a downscaled mean-frame RGB preview from a TIFF and save it as PNG."""
    data, axes = _read_tif_frames(tif_path)
    mean_frame = _mean_over_frames(data, axes)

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
    """Move an uploaded TIFF into its project folder and generate preview.png."""
    project_dir.mkdir(parents=True, exist_ok=True)
    tif_dest = project_dir / uploaded_path.name
    tif_dest.unlink(missing_ok=True)
    shutil.move(str(uploaded_path), str(tif_dest))
    preview_path = project_dir / PREVIEW_FILENAME
    return create_tif_preview(tif_dest, preview_path, size=size)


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
        on_delete: Callable[[str], None] | None = None,
    ) -> None:
        self.name = name
        self.selected = False
        self.uploaded = False
        self.directory: Path | None = None
        self.preview: np.ndarray | None = None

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
        )
        self.close_button = ft.IconButton(
            icon=ft.Icons.CLEAR,
            icon_color=ft.Colors.WHITE,
            on_click=(lambda _: on_delete(self.name)) if on_delete else None,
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

    def set_selected(self, selected: bool) -> None:
        """Set selection state and update the tile highlight border."""
        self.selected = selected
        self.selection_border.visible = selected

    def toggle_selection(self, _: ft.Event[ft.Container] | None = None) -> None:
        """Toggle selection state of this project tile."""
        self.set_selected(not self.selected)

    def update_progress(self, value: float | None) -> None:
        """Update the upload progress ring value."""
        progress = 0.0 if value is None else float(value)
        self.progress_ring.value = progress

    def complete_upload(self) -> None:
        """Mark upload as finished, hide progress ring, and select the tile."""
        self.uploaded = True
        self.progress_ring.visible = False
        self.set_selected(True)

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

    def __init__(self) -> None:
        self._items: dict[str, Project] = {}
        self.grid = ft.Row(
            wrap=True,
            spacing=5,
            run_spacing=5,
            controls=[],
        )
        self.gui = ft.Container(
            expand=True,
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

    def add(self, name: str) -> Project:
        """Create and register a new project by unique name."""
        if name in self._items:
            raise ValueError(f"{name} already exists")
        project = Project(name, on_delete=self.delete)
        self._items[name] = project
        self.update()
        return project

    def delete(self, name: str) -> None:
        """Remove a project by name and refresh the grid."""
        if name not in self._items:
            raise ValueError(f"{name} doesn't exist")
        self._items.pop(name)
        self.update()

    def update(self) -> None:
        """Synchronize the grid controls with the current projects."""
        self.grid.controls = [project.tile for project in self._items.values()]
        _safe_update(self.gui)


class SidebarPanel:
    """Sidebar panel managing project uploads, batch actions, and tiles."""

    def __init__(self, page: ft.Page) -> None:
        self.page = page
        self.projects = Projects()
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
        )
        self.export_button = ft.Button(
            content="Download Projects",
            icon=ft.Icons.DOWNLOAD,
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
                            ft.Row(
                                controls=[
                                    self.segmentation_button,
                                    self.graph_button,
                                    self.figure_button,
                                ],
                            ),
                            self.projects.gui,
                        ],
                    ),
                ),
            ],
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

        if file_path.suffix.lower() in TIF_EXTENSIONS:
            storage_dir = get_storage_dir()
            uploaded_path = storage_dir / "uploads" / file_path.name
            if not uploaded_path.exists():
                return
            project_dir = storage_dir / name
            preview = await asyncio.to_thread(
                save_tif_project, uploaded_path, project_dir
            )
            project.directory = project_dir
            await project.update_preview(preview)

        project.complete_upload()


class EditorPanel:
    """2D slice editor panel with contrast, brush, mode, and frame controls."""

    def __init__(self) -> None:
        self.image_contrast = ft.RangeSlider(
            start_value=0,
            end_value=1,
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
            max=10,
            divisions=10,
            label="0",
            on_change=update_slider_label,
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
            horizontal_alignment=ft.CrossAxisAlignment.CENTER,
            controls=[toolbar, canvas],
        )


class VatApp:
    """Top-level coordinator for the Vascular Analysis Tool interface."""

    def __init__(self, page: ft.Page) -> None:
        self.page = page
        self.sidebar = SidebarPanel(page)
        self.editor = EditorPanel()
        self.viewer = ViewerPanel()

        self.sidebar_switch = ft.TextButton(
            content="Projects",
            icon=ft.Icons.UNFOLD_LESS,
            on_click=self._toggle_sidebar,
        )
        self.editor_switch = ft.Switch(
            value=True,
            on_change=self._toggle_editor,
            label_position=ft.LabelPosition.LEFT,
            label=ft.Row(
                controls=[
                    ft.Icon(ft.Icons.LAYERS),
                    ft.Text("2D Editor  "),
                ],
            ),
        )
        self.viewer_switch = ft.Switch(
            value=True,
            on_change=self._toggle_viewer,
            label_position=ft.LabelPosition.LEFT,
            label=ft.Row(
                controls=[
                    ft.Icon(ft.Icons.VIEW_IN_AR),
                    ft.Text("3D Viewer  "),
                ],
            ),
        )
        self.repo_button = ft.Button(
            content="Github Repository",
            icon=ft.Icons.OPEN_IN_NEW,
            action=ft.OpenUrl(url=REPO_URL),
        )

        self.page.title = APP_TITLE
        self.page.theme = ft.Theme(color_scheme_seed=ft.Colors.GREEN)
        self.page.theme_mode = ft.ThemeMode.DARK
        self.page.appbar = ft.AppBar(
            leading=self.sidebar_switch,
            leading_width=120,
            title=ft.Text(self.page.title),
            actions=[
                self.editor_switch,
                ft.VerticalDivider(),
                self.viewer_switch,
                ft.VerticalDivider(),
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

    def _toggle_sidebar(self, _: ft.Event[ft.TextButton] | None = None) -> None:
        self.sidebar.layout.visible = not self.sidebar.layout.visible
        self.sidebar_switch.icon = (
            ft.Icons.UNFOLD_LESS
            if self.sidebar.layout.visible
            else ft.Icons.UNFOLD_MORE
        )

    def _toggle_editor(self, e: ft.Event[ft.Switch]) -> None:
        enabled = bool(e.control.value)
        self.viewer_switch.disabled = not enabled
        self.editor.layout.visible = enabled

    def _toggle_viewer(self, e: ft.Event[ft.Switch]) -> None:
        enabled = bool(e.control.value)
        self.editor_switch.disabled = not enabled
        self.viewer.layout.visible = enabled

    async def _update_images(self) -> None:
        await asyncio.sleep(1)
        if self.editor.layout.visible:
            await self.editor.raw_image.render(
                np.random.randint(0, 256, (10, 10, 3), dtype="uint8")
            )
        if self.viewer.layout.visible:
            await self.viewer.raw_image.render(
                np.random.randint(0, 256, (10, 10, 3), dtype="uint8")
            )

    async def run_preview_loop(self) -> None:
        """Continuously update visible viewer canvases until cancelled."""
        try:
            while True:
                try:
                    await self._update_images()
                except TimeoutError:
                    continue
        except asyncio.CancelledError:
            return

    def mount(self) -> None:
        """Attach the main layout to the page and start background tasks."""
        self.page.add(self.views)
        self.page.run_task(self.run_preview_loop)


async def main(page: ft.Page) -> None:
    """Application entry point for Flet."""
    app = VatApp(page)
    app.mount()


if __name__ == "__main__":
    data_dir = get_storage_dir()
    ft.run(main, upload_dir=data_dir / "uploads", assets_dir=data_dir)
