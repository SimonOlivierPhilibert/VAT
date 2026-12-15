import asyncio
import os
from pathlib import Path

import flet as ft
import numpy as np
import tifffile

os.environ['FLET_SECRET_KEY'] = os.urandom(12).hex()
repo_url = "https://github.com/SimonOlivierPhilibert/VAT"
radius = 20


class Project:

    def __init__(self, name: str) -> None:
        self.name = name
        self.selected = False
        self.controls = dict(
            preview=ft.RawImage(
                height=128,
                width=128,
                fit=ft.BoxFit.FILL,
                filter_quality=ft.FilterQuality.NONE,
            ),
            title=ft.Text(
                value=self.name,
                color=ft.Colors.WHITE,
            ),
            open=ft.IconButton(
                icon=ft.Icons.LAUNCH,
                icon_color=ft.Colors.WHITE,
            ),
            close=ft.IconButton(
                icon=ft.Icons.CLEAR,
                icon_color=ft.Colors.WHITE,
            ),
            progress=ft.ProgressRing(
                value=0.,
                height=50,
                width=50,
                stroke_width=5,
            ),
        )
        
        self.tile = ft.Stack(
            width=128,
            height=128,
            controls=[
                ft.Container(
                    expand=True,
                    content=self.controls['preview'],
                    border_radius=radius,
                    on_click=self.select,
                ),
                ft.Container(
                    visible=False,
                    expand=True,
                    border_radius=radius,
                    border=ft.Border.all(width=3, color=ft.Colors.PRIMARY),
                    ignore_interactions=True,
                ),
                ft.Container(
                    alignment=ft.Alignment.CENTER,
                    content=self.controls['progress'],
                    ignore_interactions=True,
                ),
                ft.Container(
                    top=0,
                    left=0,
                    content=self.controls['open'],
                ),
                ft.Container(
                    top=0,
                    right=0,
                    content=self.controls['close'],
                ),
                ft.Container(
                    alignment=ft.Alignment.BOTTOM_CENTER,
                    content=self.controls['title'],
                    ignore_interactions=True,
                    padding=5,
                ),
            ],
        )

    def __eq__(self, x) -> bool:
        return self.name == x

    def select(self) -> None:
        self.selected = not self.selected
        self.tile.controls[1].visible = self.selected

    def update_progress(self, value: float) -> None:
        self.controls['progress'].value = value

    async def update_preview(
            self,
            array: np.ndarray | None = None,
        ) -> None:
        self.preview = np.ones((128, 128, 3), dtype='uint8')*63 if array is None else array
        await self.controls['preview'].render(self.preview, premultiplied=True)
    
class Projects:

    def __init__(self) -> None:
        self.projects = []
        self.gui = ft.Container(
            expand=True,
            content=ft.Column(
                expand=True,
                scroll=ft.ScrollMode.AUTO,
                controls=[
                    ft.Row(
                        wrap=True,
                        spacing=5,
                        run_spacing=5,
                        controls=[],
                    ),
                ],
            ),
        )

    def __len__(self) -> int:
        return len(self.projects)
    
    def delete(self, name: str) -> None:
        if name not in self.projects:
            raise ValueError(f'{name} doesn\'t exist')
        project = self.projects.pop(self.projects.index(name))
        del project
        self.update()

    def add(self, name: str) -> None:
        if name in self.projects:
            raise ValueError(f'{name} already exists')
        project = Project(name)
        self.projects.append(project)
        self.update()
        return project

    def __getitem__(self, name: str) -> Project:
        return self.projects[self.projects.index(name)]

    def update(self) -> None:
        self.gui.content.controls[0].controls = []
        for project in self.projects:
            project.controls['close'].on_click = lambda _: self.delete(project.name)
            self.gui.content.controls[0].controls.append(project.tile)
        self.gui.update()


async def main(page: ft.Page):

    radius = 20

    def display_value(
        e: ft.Event[ft.Slider],
        values: list[int] | None = None,
    ) -> None:
        print(e.data)
        e.control.label = int(e.data) if values is None else values[int(e.data)]

    def toggle_sidebar() -> None:
        sidebar_layout.visible = not sidebar_layout.visible
        sidebar_switch.icon = (ft.Icons.UNFOLD_LESS
                               if sidebar_layout.visible
                               else ft.Icons.UNFOLD_MORE)

    sidebar_switch = ft.TextButton(
        content='Projects',
        icon=ft.Icons.UNFOLD_LESS,
        on_click=toggle_sidebar,
    )

    def toggle_editor(
        e: ft.Event[ft.Switch],
    ) -> None:
        viewer_switch.disabled = not e.data
        editor_layout.visible = e.data

    editor_switch = ft.Switch(
        value=True,
        on_change=toggle_editor,
        label_position=ft.LabelPosition.LEFT,
        label=ft.Row(
            controls=[
                ft.Icon(ft.Icons.LAYERS),
                ft.Text('2D Editor  '),
            ],
        ),
    )

    def toggle_viewer(
        e: ft.Event[ft.Switch],
    ) -> None:
        editor_switch.disabled = not e.data
        viewer_layout.visible = e.data

    viewer_switch = ft.Switch(
        value=True,
        on_change=toggle_viewer,
        label_position=ft.LabelPosition.LEFT,
        label=ft.Row(
            controls=[
                ft.Icon(ft.Icons.VIEW_IN_AR),
                ft.Text('3D Viewer  '),
            ],
        ),
    )

    repo_button = ft.Button(
        content='Github Repository',
        icon=ft.Icons.OPEN_IN_NEW,
        action=ft.OpenUrl(url=repo_url),
    )

    page.title = 'MICHe Lab\'s Vascular Analysis Tool'
    page.appbar = ft.AppBar(
        leading=sidebar_switch,
        leading_width=120,
        title=ft.Text(page.title),
        actions=[
            editor_switch,
            ft.VerticalDivider(),
            viewer_switch,
            ft.VerticalDivider(),
            repo_button],
        actions_padding=10,
        bgcolor=ft.Colors.SHADOW,
        elevation_on_scroll=0,
    )
    page.theme = ft.Theme(color_scheme_seed=ft.Colors.GREEN)
    page.theme_mode = ft.ThemeMode.DARK

    projects = Projects()

    async def handle_result(e: ft.FilePickerResultEvent):
        files = []
        for file in e.files:
            name = Path(file.name).stem
            try:
                project = projects.add(name)
            except ValueError:
                continue
            await project.update_preview()
            files.append(
                ft.FilePickerUploadFile(
                    name=file.name,
                    upload_url=page.get_upload_url(
                        file_name=file.name,
                        expires=600
                    )
                )
            )
        if files:
            await picker.upload(files=files)

    def handle_upload(e: ft.FilePickerUploadEvent):
        project = projects[Path(e.file_name).stem]
        project.update_progress(e.progress)
        if e.progress == 1:
            project.select()
            project.controls['progress'].visible = False

    picker = ft.FilePicker(
        on_result=handle_result,
        on_upload=handle_upload,
    )
    page.services.append(picker)

    sidebar_controls = dict(
        import_button=ft.Button(
            content='Upload Projects',
            icon=ft.Icons.UPLOAD,
            action=ft.PickFiles(
                file_picker=picker,
                allow_multiple=True,
                file_type=ft.FilePickerFileType.CUSTOM,
                allowed_extensions=[
                    'tif',
                    'tiff',
                    'zip',
                ],
            ),
        ),
        remove_button=ft.Button(
            content='Remove Projects',
            icon=ft.Icons.DELETE,
        ),
        export_button=ft.Button(
            content='Download Projects',
            icon=ft.Icons.DOWNLOAD,
        ),
        segmentation_button=ft.Button(
            content='Segmentation',
            icon=ft.Icons.BROKEN_IMAGE_OUTLINED,
        ),
        graph_button=ft.Button(
            content='Graph',
            icon=ft.Icons.SHARE,
        ),
        figure_button=ft.Button(
            content='Figure',
            icon=ft.Icons.VIEW_IN_AR,
        ),
    )

    '''
        model_version=ft.Dropdown(
            value='Model1',
            text='Choose model',
            options=[
                ft.DropdownOption(
                    key='Model1',
                    text='Lightweight Model',
                ),
                ft.DropdownOption(
                    key='Model2',
                    text='Heavy Model',
                ),
            ],
        ),
        batch_size=ft.Slider(
            value=0,
            min=0,
            max=8,
            divisions=9,
            on_change=lambda e: display_value(e, [1, 4, 8, 16, 32, 64, 128, 256, 512]),
            expand=True,
        ),
        download_mode=ft.SegmentedButton(
            selected=['archive'],
            show_selected_icon=False,
            segments=[
                ft.Segment(
                    value='archive',
                    icon=ft.Icons.FOLDER_ZIP,
                    label='Project Archives'
                ),
                ft.Segment(
                    value='file',
                    icon=ft.Icons.INSERT_DRIVE_FILE,
                    label='Individual Files'
                ),
            ],   
        ),
        file_selection=ft.Dropdown(
            value='1',
            text='Choose file',
            options=[
                ft.DropdownOption(
                    key='1',
                    text='Raw Angiogram',
                ),
                ft.DropdownOption(
                    key='2',
                    text='Segmentation',
                ),
                ft.DropdownOption(
                    key='3',
                    text='Model Segmentation',
                ),
                ft.DropdownOption(
                    key='4',
                    text='Manual Retouchs',
                ),
                ft.DropdownOption(
                    key='5',
                    text='Input Scribbles',
                ),
                ft.DropdownOption(
                    key='6',
                    text='Vascular Graph',
                ),
                ft.DropdownOption(
                    key='7',
                    text='Interactive Figure',
                ),
                ft.DropdownOption(
                    key='8',
                    text='Config File',
                ),
            ],
        ),
    )
    '''

    sidebar_layout = ft.Column(
        expand=True,
        controls=[
            ft.Container(
                expand=True,
                padding=10,
                border_radius=radius,
                bgcolor=ft.Colors.SHADOW,
                content=ft.Column(
                    intrinsic_width=True,
                    alignment=ft.MainAxisAlignment.START,
                    horizontal_alignment=ft.CrossAxisAlignment.START,
                    controls=[
                        ft.Row(
                            controls=[
                                sidebar_controls['import_button'],
                                sidebar_controls['remove_button'],
                                sidebar_controls['export_button'],
                            ],
                        ),
                        ft.Row(
                            controls=[
                                sidebar_controls['segmentation_button'],
                                sidebar_controls['graph_button'],
                                sidebar_controls['figure_button'],   
                            ],
                        ),
                        projects.gui,
                    ]
                ),
            ),
        ],
    )

    
    editor_controls = dict(
        image_contrast=ft.RangeSlider(
            start_value=0,
            end_value=1,
            expand=True,
        ),
        brush_radius=ft.Slider(
            value=0,
            min=0,
            max=10,
            divisions=10,
            on_change=lambda e: display_value(e, [1, 2, 3, 4, 5, 10, 20, 30, 50, 75, 100]),
            expand=True,
        ),
        clear_layer=ft.IconButton(
            icon=ft.Icons.CLEAR,
            tooltip=ft.Tooltip(
                message='Clear active layer'
            ),
        ),
        clear_all=ft.IconButton(
            icon=ft.Icons.DELETE_SWEEP,
            tooltip=ft.Tooltip(
                message='Clear all layers'
            ),
        ),
        mode=ft.SegmentedButton(
            selected=['retouch'],
            show_selected_icon=False,
            segments=[
                ft.Segment(
                    value='retouch',
                    icon=ft.Icons.AUTO_AWESOME,
                    label='Retouch'
                ),
                ft.Segment(
                    value='scribble',
                    icon=ft.Icons.GESTURE,
                    label='Scribble'
                ),
            ],
        ),
        tool=ft.SegmentedButton(
            selected=['move'],
            show_selected_icon=False,
            segments=[
                ft.Segment(
                    value='move',
                    icon=ft.Icons.PAN_TOOL,
                    label='Pan'
                ),
                ft.Segment(
                    value='edit',
                    icon=ft.Icons.BRUSH,
                    label='Draw'
                ),
            ],
        ),
        frame=ft.Slider(
            value=0,
            min=0,
            max=10,
            divisions=10,
            on_change=display_value,
        ),
        view=ft.InteractiveViewer(
            aspect_ratio=None,
            expand=True,
            min_scale=1,
            max_scale=10,
            content=ft.RawImage(
                fit=ft.BoxFit.CONTAIN,
                filter_quality=ft.FilterQuality.NONE,
            ),
        ),
    )

    editor_layout = ft.Column(
        expand=True,
        horizontal_alignment=ft.CrossAxisAlignment.CENTER,
        controls=[
            ft.Container(
                padding=10,
                border_radius=radius,
                bgcolor=ft.Colors.SHADOW,
                content=ft.Column(
                    intrinsic_width=True,
                    alignment=ft.MainAxisAlignment.START,
                    horizontal_alignment=ft.CrossAxisAlignment.CENTER,
                    controls=[
                        ft.Row(
                            alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
                            controls=[
                                ft.Column(
                                    expand=True,
                                    spacing=0,
                                    horizontal_alignment=ft.CrossAxisAlignment.CENTER,
                                    controls=[
                                        ft.Text(
                                            value='Image Constrast'
                                        ),
                                        editor_controls['image_contrast'],
                                    ],
                                ),
                                ft.Column(
                                    expand=True,
                                    spacing=0,
                                    horizontal_alignment=ft.CrossAxisAlignment.CENTER,
                                    controls=[
                                        ft.Text(
                                            value='Brush Radius'
                                        ),
                                        editor_controls['brush_radius'],
                                    ],
                                ),
                            ],
                        ),
                        ft.Row(
                            alignment=ft.MainAxisAlignment.CENTER,
                            controls=[
                                editor_controls['mode'],
                                editor_controls['tool'],
                                editor_controls['clear_layer'],
                                editor_controls['clear_all'],
                            ],
                        ),
                    ],
                ),
            ),
            ft.Container(
                expand=True,
                border_radius=radius,
                bgcolor=ft.Colors.SHADOW,
                content=ft.Column(
                    spacing=0,
                    controls=[
                        ft.Row(
                            expand=True,
                            controls=[
                                editor_controls['view'],
                            ],
                        ),
                        editor_controls['frame'],
                    ],
                ),
            ),
        ],
    )

    viewer_controls = dict(
        refresh=ft.Button(
            content='Reload Figure',
            icon=ft.Icons.SYNC,
        ),
        graph=ft.Button(
            content='Extract Graph',
            icon=ft.Icons.SHARE,
        ),
        view=ft.InteractiveViewer(
            aspect_ratio=None,
            expand=True,
            min_scale=1,
            max_scale=10,
            content=ft.RawImage(
                fit=ft.BoxFit.CONTAIN,
                filter_quality=ft.FilterQuality.NONE
            ),
        ),
    )

    viewer_layout = ft.Column(
        expand=True,
        horizontal_alignment=ft.CrossAxisAlignment.CENTER,
        controls=[
            ft.Container(
                padding=10,
                border_radius=radius,
                bgcolor=ft.Colors.SHADOW,
                content=ft.Row(
                    tight=True,
                    alignment=ft.MainAxisAlignment.CENTER,
                    controls=[
                        viewer_controls['graph'],
                        viewer_controls['refresh'],
                    ],
                ),
            ),
            ft.Container(
                expand=True,
                border_radius=radius,
                bgcolor=ft.Colors.SHADOW,
                content=ft.Row(
                    expand=True,
                    controls=[
                        viewer_controls['view'],
                    ],
                ),
            ),
        ],
    )

    views = ft.Row(
        spacing=20,
        expand=True,
        controls=[
            sidebar_layout,
            editor_layout,
            viewer_layout,
        ],
    )

    page.add(views)

    async def update_images():
        await asyncio.sleep(1)
        if editor_layout.visible:
            await editor_controls['view'].content.render(np.random.randint(0, 256, (10, 10, 3), dtype='uint8'))
        if viewer_layout.visible:
            await viewer_controls['view'].content.render(np.random.randint(0, 256, (10, 10, 3), dtype='uint8'))

    while True:
        await update_images()
        

if __name__ == "__main__":
    DIR = Path(os.getenv('FLET_APP_STORAGE_DATA', './'))
    ft.run(main, upload_dir=DIR/'uploads', assets_dir=DIR)
    #uv run flet run --web main.py