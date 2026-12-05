from pydantic import validator
from ayon_server.settings import (
    BaseSettingsModel,
    SettingsField,
    normalize_name,
    ensure_unique_names,
    task_types_enum,
    anatomy_template_items_enum
)


class ProductTypeSmartSelectModel(BaseSettingsModel):
    _layout = "expanded"
    name: str = SettingsField("", title="Product type")
    task_names: list[str] = SettingsField(
        default_factory=list, title="Task names"
    )

    @validator("name")
    def normalize_value(cls, value):
        return normalize_name(value)


class ProductNameProfile(BaseSettingsModel):
    _layout = "expanded"

    product_base_types: list[str] = SettingsField(
        default_factory=list,
        title="Product base types",
    )
    product_types: list[str] = SettingsField(
        default_factory=list,
        title="Product types",
    )
    host_names: list[str] = SettingsField(
        default_factory=list,
        title="Host names",
    )
    task_types: list[str] = SettingsField(
        default_factory=list,
        title="Task types",
        enum_resolver=task_types_enum,
    )
    task_names: list[str] = SettingsField(
        default_factory=list,
        title="Task names",
    )
    template: str = SettingsField(
        "",
        title="Template",
        regex=r"^[<>{}\[\]a-zA-Z0-9_.]+$",
    )


class FilterCreatorProfile(BaseSettingsModel):
    """Provide list of allowed Creator identifiers for context"""

    _layout = "expanded"
    host_names: list[str] = SettingsField(
        default_factory=list, title="Host names"
    )
    task_types: list[str] = SettingsField(
        default_factory=list,
        title="Task types",
        enum_resolver=task_types_enum
    )
    task_names: list[str] = SettingsField(
        default_factory=list,
        title="Task names")
    creator_labels: list[str] = SettingsField(
        default_factory=list,
        title="Allowed Creator Labels",
        description="Copy creator label from Publisher, regex supported."
    )


class CreatorToolModel(BaseSettingsModel):
    # TODO this was dynamic dictionary '{name: task_names}'
    product_types_smart_select: list[ProductTypeSmartSelectModel] = (
        SettingsField(
            default_factory=list,
            title="Create Smart Select"
        )
    )
    # TODO: change to False in next releases
    use_legacy_product_names_for_renders: bool = SettingsField(
        True,
        title="Use legacy product names for renders",
        description="Use product naming templates for renders. "
                    "This is for backwards compatibility enabled by default."
                    "When enabled, it will ignore any templates for renders "
                    "that are set in the product name profiles.")

    product_name_profiles: list[ProductNameProfile] = SettingsField(
        default_factory=list,
        title="Product name profiles"
    )

    filter_creator_profiles: list[FilterCreatorProfile] = SettingsField(
        default_factory=list,
        title="Filter creator profiles",
        description=(
            "Limit which creators are shown per context.\n\n"
            "Allowed list of creator labels that will be only shown if the"
            " profile matches the context."
        ),
    )

    @validator("product_types_smart_select")
    def validate_unique_name(cls, value):
        ensure_unique_names(value)
        return value


class WorkfileTemplateProfile(BaseSettingsModel):
    _layout = "expanded"
    task_types: list[str] = SettingsField(
        default_factory=list,
        title="Task types",
        enum_resolver=task_types_enum
    )
    # TODO this should use hosts enum
    host_names: list[str] = SettingsField(
        default_factory=list,
        title="Host names",
    )
    # TODO this was using project anatomy template name
    workfile_template: str = SettingsField("", title="Workfile template")


class LastWorkfileOnStartupProfile(BaseSettingsModel):
    _layout = "expanded"
    # TODO this should use hosts enum
    host_names: list[str] = SettingsField(
        default_factory=list,
        title="Host names",
    )
    task_types: list[str] = SettingsField(
        default_factory=list,
        title="Task types",
        enum_resolver=task_types_enum
    )
    task_names: list[str] = SettingsField(
        default_factory=list,
        title="Task names",
    )
    enabled: bool = SettingsField(True, title="Enabled")
    use_last_published_workfile: bool = SettingsField(
        True, title="Use last published workfile"
    )


class WorkfilesToolOnStartupProfile(BaseSettingsModel):
    _layout = "expanded"
    # TODO this should use hosts enum
    host_names: list[str] = SettingsField(
        default_factory=list,
        title="Host names",
    )
    task_types: list[str] = SettingsField(
        default_factory=list,
        title="Task types",
        enum_resolver=task_types_enum
    )
    task_names: list[str] = SettingsField(
        default_factory=list,
        title="Task names",
    )
    enabled: bool = SettingsField(True, title="Enabled")


class ExtraWorkFoldersProfile(BaseSettingsModel):
    _layout = "expanded"
    # TODO this should use hosts enum
    host_names: list[str] = SettingsField(
        default_factory=list,
        title="Host names",
    )
    task_types: list[str] = SettingsField(
        default_factory=list,
        title="Task types",
        enum_resolver=task_types_enum
    )
    task_names: list[str] = SettingsField(
        default_factory=list, title="Task names"
    )
    folders: list[str] = SettingsField(default_factory=list, title="Folders")


class WorkfilesLockProfile(BaseSettingsModel):
    _layout = "expanded"
    # TODO this should use hosts enum
    host_names: list[str] = SettingsField(
        default_factory=list,
        title="Host names",
    )
    enabled: bool = SettingsField(True, title="Enabled")


class AYONMenuModel(BaseSettingsModel):
    _layout = "expanded"
    version_up_current_workfile: bool = SettingsField(
        False,
        title="Version Up Workfile",
        description="Add 'Version Up Workfile' to AYON menu"
    )


class GeneralToolsModel(BaseSettingsModel):
    use_task_type_sorting: bool = SettingsField(
        True,
        title="Use task type sorting",
        description=(
            "Sort tasks in UIs based on task types order in Anatomy."
        )
    )


class WorkfilesToolModel(BaseSettingsModel):
    workfile_template_profiles: list[WorkfileTemplateProfile] = SettingsField(
        default_factory=list,
        title="Workfile template profiles"
    )
    last_workfile_on_startup: list[LastWorkfileOnStartupProfile] = (
        SettingsField(
            default_factory=list,
            title="Open last workfile on launch"
        )
    )
    open_workfile_tool_on_startup: list[WorkfilesToolOnStartupProfile] = (
        SettingsField(
            default_factory=list,
            title="Open workfile tool on launch"
        )
    )
    extra_folders: list[ExtraWorkFoldersProfile] = SettingsField(
        default_factory=list,
        title="Extra work folders"
    )
    workfile_lock_profiles: list[WorkfilesLockProfile] = SettingsField(
        default_factory=list,
        title="Workfile lock profiles"
    )


def _product_types_enum():
    return [
        "action",
        "animation",
        "assembly",
        "audio",
        "backgroundComp",
        "backgroundLayout",
        "camera",
        "editorial",
        "gizmo",
        "image",
        "imagesequence",
        "layout",
        "look",
        "matchmove",
        "mayaScene",
        "model",
        "nukenodes",
        "plate",
        "pointcache",
        "prerender",
        "redshiftproxy",
        "reference",
        "render",
        "review",
        "rig",
        "setdress",
        "take",
        "usd",
        "vdbcache",
        "vrayproxy",
        "workfile",
        "xgen",
        "yetiRig",
        "yeticache"
    ]


def filter_type_enum():
    return [
        {"value": "is_allow_list", "label": "Allow list"},
        {"value": "is_deny_list", "label": "Deny list"},
    ]


class LoaderProductTypeFilterProfile(BaseSettingsModel):
    _layout = "expanded"
    # TODO this should use hosts enum
    host_names: list[str] = SettingsField(
        default_factory=list,
        title="Host names",
    )
    task_types: list[str] = SettingsField(
        default_factory=list,
        title="Task types",
        enum_resolver=task_types_enum
    )
    filter_type: str = SettingsField(
        "is_allow_list",
        title="Filter type",
        section="Product type filter",
        enum_resolver=filter_type_enum
    )
    filter_product_types: list[str] = SettingsField(
        default_factory=list,
        title="Product types",
        enum_resolver=_product_types_enum
    )


class LoaderActionsModel(BaseSettingsModel):
    copy_file_path: bool = SettingsField(
        True,
        title="Copy file path",
        description=(
            "Show the action for copying a published file path to the "
            "clipboard in the loader."
        ),
    )
    copy_file: bool = SettingsField(
        True,
        title="Copy file",
        description="Show the action for copying a published file.",
    )
    open_file: bool = SettingsField(
        True,
        title="Open file action",
        description="Show the action for opening a published file.",
    )
    delete_old_versions: bool = SettingsField(
        True,
        title="Delete old versions",
        description="Show the action for deleting old versions.",
    )
    delete_selected_versions: bool = SettingsField(
        True,
        title="Delete selected versions",
        description="Show the action for deleting selected versions.",
    )
    calculate_versions_size: bool = SettingsField(
        True,
        title="Calculate versions size",
        description="Show the action for calculating versions size.",
    )
    create_hero_version: bool = SettingsField(
        True,
        title="Create hero version",
        description="Show the action for creating a hero version.",
    )


class LoaderToolModel(BaseSettingsModel):
    use_legacy_loader: bool = SettingsField(
        False,
        title="Use legacy loader",
        description="Use legacy loader UI.",
    )
    actions: LoaderActionsModel = SettingsField(
        default_factory=LoaderActionsModel,
        title="Actions",
    )
    product_type_filter_profiles: list[LoaderProductTypeFilterProfile] = (
        SettingsField(default_factory=list, title="Product type filtering")
    )


class BrowserDefaultActionProfile(BaseSettingsModel):
    _layout = "expanded"
    # TODO this should use hosts enum
    host_names: list[str] = SettingsField(
        default_factory=list,
        title="Host names",
    )
    task_types: list[str] = SettingsField(
        default_factory=list,
        title="Task types",
        enum_resolver=task_types_enum
    )
    task_names: list[str] = SettingsField(
        default_factory=list,
        title="Task names"
    )
    product_base_types: list[str] = SettingsField(
        default_factory=list,
        title="Product base types"
    )
    double_click_actions: list[str] = SettingsField(
        default_factory=list,
        title="Double click actions",
        section="Default actions",
        description=(
            "Actions to run when a version is double clicked, in order of"
            " preference. The first action available for the version is"
            " used. Use the label of the action as shown in the context"
            " menu, e.g. 'Open file', or add the representation name to"
            " use a specific representation, e.g. 'Open file / exr'. For"
            " example 'Load image / exr' then 'Open file / mov' loads"
            " the exr, or opens the mov if there is no exr. A loader"
            " matches with or without grouping of loaders in the menu,"
            " e.g. 'Load image', 'Load image / exr' or 'Load image (exr)'."
            " A loader plugin name or action identifier works too. Leave"
            " empty to do nothing."
        ),
    )
    spacebar_actions: list[str] = SettingsField(
        default_factory=list,
        title="Spacebar actions",
        description=(
            "Actions to run when the space bar is pressed on a version,"
            " in order of preference. Accepts the same values as"
            " 'Double click actions'. Leave empty to do nothing."
        ),
    )


class BrowserToolModel(BaseSettingsModel):
    default_action_profiles: list[BrowserDefaultActionProfile] = (
        SettingsField(
            default_factory=list,
            title="Default action profiles",
            description=(
                "Define which action runs on double click and on space bar"
                " press. The profile is matched against the host and"
                " the task and product of the version."
            ),
        )
    )


class PublishTemplateNameProfile(BaseSettingsModel):
    _layout = "expanded"
    product_base_types: list[str] = SettingsField(
        default_factory=list,
        title="Product base types"
    )
    host_names: list[str] = SettingsField(
        default_factory=list,
        title="Host names"
    )
    task_types: list[str] = SettingsField(
        default_factory=list,
        title="Task types",
        enum_resolver=task_types_enum
    )
    task_names: list[str] = SettingsField(
        default_factory=list,
        title="Task names"
    )
    template_name: str = SettingsField(
        "",
        title="Template name",
        enum_resolver=anatomy_template_items_enum(category="publish")
    )


class HeroTemplateNameProfile(BaseSettingsModel):
    _layout = "expanded"
    product_base_types: list[str] = SettingsField(
        default_factory=list,
        title="Product base types",
    )
    host_names: list[str] = SettingsField(
        default_factory=list,
        title="Host names",
    )
    task_types: list[str] = SettingsField(
        default_factory=list,
        title="Task types",
        enum_resolver=task_types_enum
    )
    task_names: list[str] = SettingsField(
        default_factory=list,
        title="Task names",
    )
    template_name: str = SettingsField(
        "",
        title="Template name",
        enum_resolver=anatomy_template_items_enum(category="hero")
    )


class CustomStagingDirProfileModel(BaseSettingsModel):
    active: bool = SettingsField(True, title="Is active")
    host_names: list[str] = SettingsField(
        default_factory=list,
        title="Host names",
    )
    task_types: list[str] = SettingsField(
        default_factory=list,
        title="Task types",
        enum_resolver=task_types_enum
    )
    task_names: list[str] = SettingsField(
        default_factory=list, title="Task names"
    )
    product_base_types: list[str] = SettingsField(
        default_factory=list, title="Product base types"
    )
    product_names: list[str] = SettingsField(
        default_factory=list, title="Product names"
    )
    custom_staging_dir_persistent: bool = SettingsField(
        False, title="Custom Staging Folder Persistent"
    )
    template_name: str = SettingsField(
        "",
        title="Template name",
        enum_resolver=anatomy_template_items_enum(category="staging")
    )


class DiscoverValidationModel(BaseSettingsModel):
    """Strictly validate publish plugins discovery.

    Artist won't be able to publish if path to publish plugin fails to be
        imported.

    """
    _isGroup = True
    enabled: bool = SettingsField(
        False,
        description="Enable strict mode of plugins discovery",
    )
    ignore_paths: list[str] = SettingsField(
        default_factory=list,
        title="Ignored paths (regex)",
        description=(
            "Paths that do match regex will be skipped in validation."
        ),
    )


class PublishToolModel(BaseSettingsModel):
    template_name_profiles: list[PublishTemplateNameProfile] = SettingsField(
        default_factory=list,
        title="Template name profiles"
    )
    hero_template_name_profiles: list[HeroTemplateNameProfile] = (
        SettingsField(
            default_factory=list,
            title="Hero template name profiles"
        )
    )
    custom_staging_dir_profiles: list[CustomStagingDirProfileModel] = (
        SettingsField(
            default_factory=list,
            title="Custom Staging Dir Profiles"
        )
    )
    discover_validation: DiscoverValidationModel = SettingsField(
        default_factory=DiscoverValidationModel,
        title="Validate plugins discovery",
    )
    comment_minimum_required_chars: int = SettingsField(
        0,
        title="Publish comment minimum required characters",
        description=(
            "Minimum number of characters required in the comment field "
            "before the publisher UI is allowed to continue publishing"
        )
    )


class DeliveryRecipeOverrideModel(BaseSettingsModel):
    _layout = "expanded"
    representation_names: list[str] = SettingsField(
        default_factory=list,
        title="Representation names",
        description="Regex supported. Empty matches any representation.",
    )
    extensions: list[str] = SettingsField(
        default_factory=list,
        title="Extensions",
        description=(
            "Lowercase extensions without dot, e.g. 'exr'. Regex supported."
            " Empty matches any extension."
        ),
    )
    product_base_types: list[str] = SettingsField(
        default_factory=list,
        title="Product base types",
        description="Empty matches any product base type.",
    )
    template_name: str = SettingsField(
        "",
        title="Template",
        description="Anatomy delivery template for matching representations.",
        enum_resolver=anatomy_template_items_enum(category="delivery"),
    )


class DeliveryRecipeModel(BaseSettingsModel):
    name: str = SettingsField(
        "",
        title="Name",
        description="Name offered in the Delivery tool.",
    )
    template_name: str = SettingsField(
        "",
        title="Default template",
        description=(
            "Anatomy delivery template for representations without"
            " a matching override."
        ),
        enum_resolver=anatomy_template_items_enum(category="delivery"),
    )
    overrides: list[DeliveryRecipeOverrideModel] = SettingsField(
        default_factory=list,
        title="Overrides",
        description="Other template for matching representations",
    )


class DeliveryToolModel(BaseSettingsModel):
    filter_type: str = SettingsField(
        "is_deny_list",
        title="Filter type",
        section="Templates shown in Delivery tool",
        description=(
            "Limit which anatomy delivery templates artists can pick."
            " Recipes can still use hidden templates."
        ),
        enum_resolver=filter_type_enum,
    )
    filter_templates: list[str] = SettingsField(
        default_factory=list,
        title="Delivery templates",
        description=(
            "Deny list hides these templates, allow list shows only these."
            " Empty deny list shows all templates."
        ),
        enum_resolver=anatomy_template_items_enum(category="delivery"),
    )
    recipes: list[DeliveryRecipeModel] = SettingsField(
        default_factory=list,
        title="Delivery recipes",
        section="Delivery recipes",
        description="Offered before the delivery templates",
    )

    @validator("recipes")
    def validate_unique_name(cls, value):
        ensure_unique_names(value)
        return value


class GlobalToolsModel(BaseSettingsModel):
    ayon_menu: AYONMenuModel = SettingsField(
        default_factory=AYONMenuModel,
        title="AYON Menu"
    )
    general: GeneralToolsModel = SettingsField(
        default_factory=GeneralToolsModel,
        title="General"
    )
    creator: CreatorToolModel = SettingsField(
        default_factory=CreatorToolModel,
        title="Creator"
    )
    Workfiles: WorkfilesToolModel = SettingsField(
        default_factory=WorkfilesToolModel,
        title="Workfiles"
    )
    loader: LoaderToolModel = SettingsField(
        default_factory=LoaderToolModel,
        title="Loader"
    )
    browser: BrowserToolModel = SettingsField(
        default_factory=BrowserToolModel,
        title="Browser"
    )
    publish: PublishToolModel = SettingsField(
        default_factory=PublishToolModel,
        title="Publish"
    )
    delivery: DeliveryToolModel = SettingsField(
        default_factory=DeliveryToolModel,
        title="Delivery",
        description=(
            "Templates and recipes offered in the Delivery tool\n\n"
            "A recipe delivers with its default template, and with another"
            " template for representations matching one of its overrides,"
            " e.g. EXRs into a plates folder. Recipes can use templates"
            " hidden from the Delivery tool.\n\n"
            "The override matching most filters wins. On a tie"
            " representation names go before extensions before product base"
            " types, then the first override in the list."
        ),
    )


DEFAULT_TOOLS_VALUES = {
    "ayon_menu": {
        "version_up_current_workfile": False
    },
    "creator": {
        "product_types_smart_select": [
            {
                "name": "Render",
                "task_names": [
                    "light",
                    "render"
                ]
            },
            {
                "name": "Model",
                "task_names": [
                    "model"
                ]
            },
            {
                "name": "Layout",
                "task_names": [
                    "layout"
                ]
            },
            {
                "name": "Look",
                "task_names": [
                    "look"
                ]
            },
            {
                "name": "Rig",
                "task_names": [
                    "rigging",
                    "rig"
                ]
            }
        ],
        "product_name_profiles": [
            {
                "product_base_types": [],
                "product_types": [],
                "host_names": [],
                "task_types": [],
                "task_names": [],
                "template": "{product[type]}{variant}"
            },
            {
                "product_base_types": [
                    "workfile"
                ],
                "product_types": [],
                "host_names": [],
                "task_types": [],
                "task_names": [],
                "template": "{product[type]}{Task[name]}"
            },
            {
                "product_base_types": [
                    "render"
                ],
                "product_types": [],
                "host_names": [],
                "task_types": [],
                "task_names": [],
                "template": "{product[type]}{Task[name]}{Variant}<_{Aov}>"
            },
            {
                "product_base_types": [
                    "renderLayer",
                    "renderPass"
                ],
                "product_types": [],
                "host_names": [
                    "tvpaint"
                ],
                "task_types": [],
                "task_names": [],
                "template": (
                    "{product[type]}{Task[name]}_{Renderlayer}_{Renderpass}"
                )
            },
            {
                "product_base_types": [
                    "review",
                    "workfile"
                ],
                "product_types": [],
                "host_names": [
                    "aftereffects",
                    "tvpaint"
                ],
                "task_types": [],
                "task_names": [],
                "template": "{product[type]}{Task[name]}"
            },
            {
                "product_base_types": ["render"],
                "product_types": [],
                "host_names": [
                    "aftereffects"
                ],
                "task_types": [],
                "task_names": [],
                "template": "{product[type]}{Task[name]}{Composition}{Variant}"
            },
            {
                "product_base_types": [
                    "staticMesh"
                ],
                "product_types": [],
                "host_names": [
                    "maya"
                ],
                "task_types": [],
                "task_names": [],
                "template": "S_{folder[name]}{variant}"
            },
            {
                "product_base_types": [
                    "skeletalMesh"
                ],
                "product_types": [],
                "host_names": [
                    "maya"
                ],
                "task_types": [],
                "task_names": [],
                "template": "SK_{folder[name]}{variant}"
            },
            {
                "product_base_types": [
                    "hda"
                ],
                "product_types": [],
                "host_names": [
                    "houdini"
                ],
                "task_types": [],
                "task_names": [],
                "template": "{folder[name]}_{variant}"
            },
            {
                "product_base_types": [
                    "textureSet"
                ],
                "product_types": [],
                "host_names": [
                    "substancedesigner"
                ],
                "task_types": [],
                "task_names": [],
                "template": "T_{folder[name]}{variant}"
            }
        ],
        "filter_creator_profiles": []
    },
    "Workfiles": {
        "workfile_template_profiles": [
            {
                "task_types": [],
                "host_names": [],
                "workfile_template": "default"
            },
            {
                "task_types": [],
                "host_names": [
                    "unreal"
                ],
                "workfile_template": "unreal"
            }
        ],
        "last_workfile_on_startup": [
            {
                "host_names": [],
                "task_types": [],
                "task_names": [],
                "enabled": True,
                "use_last_published_workfile": False
            }
        ],
        "open_workfile_tool_on_startup": [
            {
                "host_names": [],
                "task_types": [],
                "task_names": [],
                "enabled": False
            }
        ],
        "extra_folders": [],
        "workfile_lock_profiles": []
    },
    "loader": {
        "use_legacy_loader": False,
        "actions": {
            "copy_file_path": True,
            "copy_file": True,
            "open_file": True,
            "delete_old_versions": True,
            "delete_selected_versions": True,
            "calculate_versions_size": True,
            "create_hero_version": True
        },
        "product_type_filter_profiles": []
    },
    "browser": {
        "default_action_profiles": [
            {
                "host_names": [],
                "task_types": [],
                "task_names": [],
                "product_base_types": [
                    "image",
                    "plate",
                    "prerender",
                    "render",
                    "review",
                    "texture",
                    "textures"
                ],
                "double_click_actions": [],
                "spacebar_actions": ["Open file"]
            }
        ]
    },
    "publish": {
        "template_name_profiles": [
            {
                "product_base_types": [],
                "host_names": [],
                "task_types": [],
                "task_names": [],
                "template_name": "default"
            },
            {
                "product_base_types": [
                    "review",
                    "render",
                    "prerender"
                ],
                "host_names": [],
                "task_types": [],
                "task_names": [],
                "template_name": "render"
            },
            {
                "product_base_types": [
                    "image",
                    "textures",
                ],
                "host_names": [
                    "substancedesigner"
                ],
                "task_types": [],
                "task_names": [],
                "template_name": "simpleUnrealTexture"
            },
            {
                "product_base_types": [
                    "staticMesh",
                    "skeletalMesh"
                ],
                "host_names": [
                    "maya"
                ],
                "task_types": [],
                "task_names": [],
                "template_name": "maya2unreal"
            },
            {
                "product_base_types": [
                    "online"
                ],
                "host_names": [
                    "traypublisher"
                ],
                "task_types": [],
                "task_names": [],
                "template_name": "online"
            },
            {
                "product_base_types": [
                    "tycache"
                ],
                "host_names": [
                    "max"
                ],
                "task_types": [],
                "task_names": [],
                "template_name": "tycache"
            },
            {
                "product_base_types": [
                    "uasset",
                    "umap"
                ],
                "host_names": [
                    "unreal"
                ],
                "task_types": [],
                "task_names": [],
                "template_name": "unrealuasset"
            }
        ],
        "hero_template_name_profiles": [
            {
                "product_base_types": [
                    "image",
                    "textures"
                ],
                "host_names": [
                    "substancedesigner"
                ],
                "task_types": [],
                "task_names": [],
                "template_name": "simpleUnrealTextureHero"
            }
        ],
        "discover_validation": {
            "enabled": False,
            "ignore_paths": [],
        },
        "comment_minimum_required_chars": 0,
    },
    "delivery": {
        "filter_type": "is_deny_list",
        "filter_templates": [],
        "recipes": [],
    },
}
