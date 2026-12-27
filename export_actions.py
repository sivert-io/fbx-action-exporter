bl_info = {
    "name": "FBX Action Exporter (Full Settings)",
    "author": "You",
    "version": (1, 1, 1),
    "blender": (4, 0, 0),
    "location": "View3D > Sidebar > Armature Tools",
    "description": "Bulk FBX exporter for actions with progress bar and per-action selection",
    "category": "Import-Export",
}

import bpy
import os
import addon_utils
from contextlib import contextmanager
from bpy.types import Operator, Panel, PropertyGroup, UIList
from bpy.props import (
    StringProperty, BoolProperty, IntProperty, FloatProperty,
    EnumProperty, CollectionProperty, PointerProperty
)


# =============================================================================
# ACTION ITEM — one entry in the scrollable action list
# =============================================================================

class ActionItem(PropertyGroup):
    enabled: BoolProperty(name="", default=True)


# =============================================================================
# ACTION LIST UI — scrollable list with checkbox + name per row
# =============================================================================

class FBXBULK_UL_actions(UIList):
    def draw_item(self, context, layout, data, item, icon, active_data, active_propname):
        row = layout.row(align=True)
        row.prop(item, "enabled", text="")
        row.label(text=item.name)


# =============================================================================
# ACTION HELPERS
# =============================================================================

def is_object_action(action):
    """True if the action can animate an object, so not a material, camera, etc."""
    if hasattr(action, "slots"):  # Blender 4.4+
        return any(slot.target_id_type in {'OBJECT', 'UNSPECIFIED'} for slot in action.slots)
    return action.id_root in {'OBJECT', 'UNSPECIFIED', ''}


def selected_action_names(p):
    """Names of the actions to export. Actions the list doesn't show yet count
    as ticked when they have Fake User on."""
    ticked = {item.name: item.enabled for item in p.action_list}
    return sorted(a.name for a in bpy.data.actions
                  if is_object_action(a) and ticked.get(a.name, a.use_fake_user))


def sync_action_list(p):
    """Rebuild the action list from bpy.data.actions.
    Keeps what is ticked. New actions are ticked when they have Fake User on."""
    all_actions    = sorted(filter(is_object_action, bpy.data.actions), key=lambda a: a.name)
    current_names  = {a.name for a in all_actions}
    existing_names = {item.name for item in p.action_list}

    if current_names == existing_names:
        return

    enabled_map = {item.name: item.enabled for item in p.action_list}
    p.action_list.clear()
    for action in all_actions:
        item         = p.action_list.add()
        item.name    = action.name
        item.enabled = enabled_map.get(action.name, action.use_fake_user)


def sync_all_scenes():
    for scene in bpy.data.scenes:
        sync_action_list(scene.fbx_export)


# =============================================================================
# EXPORT HELPERS — set up the rig for one action, then put everything back
# =============================================================================

TRANSFORM_PROPS = ("location", "rotation_quaternion", "rotation_euler", "rotation_axis_angle", "scale")


def read_pose(obj):
    """Transforms, custom properties and constraint influences of the object and its bones."""
    pose = {}
    for name, owner in [(None, obj)] + [(bone.name, bone) for bone in obj.pose.bones]:
        pose[name] = (
            {prop: tuple(getattr(owner, prop)) for prop in TRANSFORM_PROPS},
            {key: value for key, value in owner.items() if isinstance(value, (bool, int, float))},
            {con.name: con.influence for con in owner.constraints},
        )
    return pose


def write_pose(obj, pose):
    for name, (transforms, custom_props, influences) in pose.items():
        owner = obj if name is None else obj.pose.bones.get(name)
        if owner is None:
            continue
        for prop, value in transforms.items():
            setattr(owner, prop, value)
        for key, value in custom_props.items():
            owner[key] = value
        for con_name, value in influences.items():
            owner.constraints[con_name].influence = value


@contextmanager
def only_action(scene, obj, action):
    """Make the action the only animation the FBX exporter finds.

    It goes in a temporary NLA strip, because the exporter names the animation
    after the strip. Without strips it names every animation after the scene."""
    if not obj.animation_data:
        obj.animation_data_create()
    anim = obj.animation_data

    start = int(action.frame_range[0])
    end   = int(action.frame_range[1])

    pose        = read_pose(obj)
    old_range   = scene.frame_start, scene.frame_end
    old_tweak   = anim.use_tweak_mode
    old_use_nla = anim.use_nla
    anim.use_tweak_mode = False
    anim.use_nla        = True

    # The exporter writes every unmuted strip on every armature in the scene
    tracks = [track for ob in scene.objects if ob.type == 'ARMATURE' and ob.animation_data
              for track in ob.animation_data.nla_tracks]
    old_solo = [track for track in tracks if track.is_solo]
    old_mute = [(track, track.mute) for track in tracks]
    # Strip names are unique per rig, so a strip of the same name would make ours "Walk.001"
    same_name = [strip for track in anim.nla_tracks for strip in track.strips if strip.name == action.name]

    temp = None
    try:
        for track in old_solo:
            track.is_solo = False
        for track in tracks:
            track.mute = True
        for strip in same_name:
            strip.name = action.name + "_"

        temp  = anim.nla_tracks.new()
        # Blender's exporter drops the last frame of strips that start before frame 0
        strip = temp.strips.new(action.name, max(start, 0), action)
        strip.action_frame_start = start
        strip.action_frame_end   = end
        if getattr(strip, "action_slot", True) is None:  # Blender 4.4+
            strip.action_slot = strip.action_suitable_slots[0]

        scene.frame_start = int(strip.frame_start)
        scene.frame_end   = int(strip.frame_end)
        yield
    finally:
        if temp:
            anim.nla_tracks.remove(temp)
        for strip in same_name:
            strip.name = action.name
        for track, mute in old_mute:
            track.mute = mute
        for track in old_solo:
            track.is_solo = True
        anim.use_nla        = old_use_nla
        anim.use_tweak_mode = old_tweak
        scene.frame_start, scene.frame_end = old_range
        # Bones the action moved would otherwise keep that pose in the next file
        write_pose(obj, pose)


def export_action(scene, obj, action, folder):
    p = scene.fbx_export
    with only_action(scene, obj, action):
        bpy.ops.export_scene.fbx('EXEC_DEFAULT',
            filepath=os.path.join(folder, f"{action.name}.fbx"),
            global_scale=p.global_scale,
            apply_scale_options=p.apply_scale_options,
            axis_forward=p.axis_forward,
            axis_up=p.axis_up,
            apply_unit_scale=p.apply_unit_scale,
            use_space_transform=p.use_space_transform,
            bake_space_transform=p.bake_space_transform,
            mesh_smooth_type=p.mesh_smooth_type,
            use_subsurf=p.use_subsurf,
            use_mesh_modifiers=p.use_mesh_modifiers,
            use_mesh_edges=p.use_mesh_edges,
            use_triangles=p.use_triangles,
            use_tspace=p.use_tspace,
            colors_type=p.colors_type,
            prioritize_active_color=p.prioritize_active_color,
            object_types={'ARMATURE'},
            use_armature_deform_only=p.use_armature_deform_only,
            add_leaf_bones=p.add_leaf_bones,
            armature_nodetype=p.armature_nodetype,
            primary_bone_axis=p.primary_bone_axis,
            secondary_bone_axis=p.secondary_bone_axis,
            bake_anim_use_nla_strips=True,
            bake_anim_use_all_actions=False,
        )


# =============================================================================
# SETTINGS
# =============================================================================

class FBXExportSettings(PropertyGroup):
    export_path:       StringProperty(name="Export Path", subtype="DIR_PATH")
    action_list:       CollectionProperty(type=ActionItem)
    action_list_index: IntProperty(default=0)

    # Transform
    global_scale: FloatProperty(name="Scale", default=1.0, min=0.001, max=1000.0)
    apply_scale_options: EnumProperty(
        name="Apply Scalings",
        items=[
            ('FBX_SCALE_NONE', "All Local", ""),
            ('FBX_SCALE_UNITS', "FBX Units Scale", ""),
            ('FBX_SCALE_CUSTOM', "FBX Custom Scale", ""),
            ('FBX_SCALE_ALL', "FBX All", "")
        ],
        default='FBX_SCALE_NONE'
    )
    axis_forward: EnumProperty(
        name="Forward",
        items=[(x, x, "") for x in ['X', 'Y', 'Z', '-X', '-Y', '-Z']],
        default='-Z'
    )
    axis_up: EnumProperty(
        name="Up",
        items=[(x, x, "") for x in ['X', 'Y', 'Z', '-X', '-Y', '-Z']],
        default='Y'
    )
    apply_unit_scale:     BoolProperty(name="Apply Unit")
    use_space_transform:  BoolProperty(name="Use Space Transform", default=True)
    bake_space_transform: BoolProperty(name="Apply Transform")

    # Geometry
    mesh_smooth_type: EnumProperty(
        name="Smoothing",
        items=[('OFF', "Normals Only", ""), ('FACE', "Face", ""), ('EDGE', "Edge", "")],
        default='OFF'
    )
    use_subsurf:            BoolProperty(name="Export Subdivision Surface")
    use_mesh_modifiers:     BoolProperty(name="Apply Modifiers", default=True)
    use_mesh_edges:         BoolProperty(name="Loose Edges")
    use_triangles:          BoolProperty(name="Triangulate Faces")
    use_tspace:             BoolProperty(name="Tangent Space")
    colors_type: EnumProperty(
        name="Vertex Colors",
        items=[('NONE', "None", ""), ('SRGB', "sRGB", ""), ('LINEAR', "Linear", "")],
        default='SRGB'
    )
    prioritize_active_color: BoolProperty(name="Prioritize Active Color")

    # Armature
    use_armature_deform_only: BoolProperty(name="Only Deform Bones")
    add_leaf_bones:           BoolProperty(name="Add Leaf Bones", default=True)
    armature_nodetype: EnumProperty(
        name="Armature FBXNode Type",
        items=[('NULL', "Null", ""), ('ROOT', "Root", ""), ('LIMBNODE', "LimbNode", "")],
        default='NULL'
    )
    primary_bone_axis: EnumProperty(
        name="Primary Bone Axis",
        items=[(x, x, "") for x in ['X', 'Y', 'Z', '-X', '-Y', '-Z']],
        default='Y'
    )
    secondary_bone_axis: EnumProperty(
        name="Secondary Bone Axis",
        items=[(x, x, "") for x in ['X', 'Y', 'Z', '-X', '-Y', '-Z']],
        default='X'
    )


# =============================================================================
# PANELS
# =============================================================================

class FBX_PT_export_main(Panel):
    bl_label      = "FBX Action Export"
    bl_idname     = "FBXBULK_PT_export_main"
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'UI'
    bl_category   = "Armature Tools"

    def draw(self, context):
        pass


class FBX_PT_path(Panel):
    bl_label      = "Export Path"
    bl_parent_id  = "FBXBULK_PT_export_main"
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'UI'
    bl_category   = "Armature Tools"
    bl_options    = {'DEFAULT_CLOSED'}

    def draw(self, context):
        self.layout.prop(context.scene.fbx_export, "export_path")


class FBX_PT_transform(Panel):
    bl_label      = "Transform"
    bl_parent_id  = "FBXBULK_PT_export_main"
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'UI'
    bl_category   = "Armature Tools"
    bl_options    = {'DEFAULT_CLOSED'}

    def draw(self, context):
        p = context.scene.fbx_export
        layout = self.layout
        layout.prop(p, "global_scale")
        layout.prop(p, "apply_scale_options")
        layout.prop(p, "axis_forward")
        layout.prop(p, "axis_up")
        layout.prop(p, "apply_unit_scale")
        layout.prop(p, "use_space_transform")
        layout.prop(p, "bake_space_transform")


class FBX_PT_geometry(Panel):
    bl_label      = "Geometry"
    bl_parent_id  = "FBXBULK_PT_export_main"
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'UI'
    bl_category   = "Armature Tools"
    bl_options    = {'DEFAULT_CLOSED'}

    def draw(self, context):
        p = context.scene.fbx_export
        layout = self.layout
        layout.prop(p, "mesh_smooth_type")
        layout.prop(p, "use_subsurf")
        layout.prop(p, "use_mesh_modifiers")
        layout.prop(p, "use_mesh_edges")
        layout.prop(p, "use_triangles")
        layout.prop(p, "use_tspace")
        layout.prop(p, "colors_type")
        layout.prop(p, "prioritize_active_color")


class FBX_PT_armature(Panel):
    bl_label      = "Armature"
    bl_parent_id  = "FBXBULK_PT_export_main"
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'UI'
    bl_category   = "Armature Tools"
    bl_options    = {'DEFAULT_CLOSED'}

    def draw(self, context):
        p = context.scene.fbx_export
        layout = self.layout
        layout.prop(p, "primary_bone_axis")
        layout.prop(p, "secondary_bone_axis")
        layout.prop(p, "armature_nodetype")
        layout.prop(p, "use_armature_deform_only")
        layout.prop(p, "add_leaf_bones")


class FBX_PT_action_list(Panel):
    bl_label      = "Actions to Export"
    bl_parent_id  = "FBXBULK_PT_export_main"
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'UI'
    bl_category   = "Armature Tools"
    bl_options    = {'DEFAULT_CLOSED'}

    def draw(self, context):
        p = context.scene.fbx_export
        layout = self.layout

        # Refresh + All/None controls
        row = layout.row(align=True)
        row.operator("export_fbx.refresh_actions", text="Refresh", icon='FILE_REFRESH')
        row.operator("export_fbx.select_actions", text="All").select_all  = True
        row.operator("export_fbx.select_actions", text="None").select_all = False

        # Scrollable list — 8 rows visible, scrollbar appears automatically
        layout.template_list(
            "FBXBULK_UL_actions", "",
            p, "action_list",
            p, "action_list_index",
            rows=8
        )


class FBX_PT_export_button(Panel):
    bl_label      = "Export"
    bl_parent_id  = "FBXBULK_PT_export_main"
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'UI'
    bl_category   = "Armature Tools"

    def draw(self, context):
        p = context.scene.fbx_export
        layout = self.layout

        if job:
            layout.progress(
                factor=job.current / job.total,
                text=f"Exporting {job.current} / {job.total}"
            )
            layout.operator("export_fbx.cancel", text="Cancel", icon='X')
            return

        total   = sum(1 for action in bpy.data.actions if is_object_action(action))
        enabled = len(selected_action_names(p))

        if enabled == 0:
            row = layout.row()
            row.enabled = False
            row.operator("export_fbx.actions", text="No Actions Selected")
        elif enabled < total:
            layout.operator("export_fbx.actions", text=f"Export {enabled} Selected Actions")
        else:
            layout.operator("export_fbx.actions", text="Export All Actions")


# =============================================================================
# OPERATORS
# =============================================================================

class RefreshActionListOperator(Operator):
    bl_idname = "export_fbx.refresh_actions"
    bl_label  = "Refresh Action List"

    def execute(self, context):
        sync_action_list(context.scene.fbx_export)
        return {'FINISHED'}


class SelectActionsOperator(Operator):
    bl_idname  = "export_fbx.select_actions"
    bl_label   = "Select Actions"
    select_all: BoolProperty()

    def execute(self, context):
        for item in context.scene.fbx_export.action_list:
            item.enabled = self.select_all
        return {'FINISHED'}


class CancelExportOperator(Operator):
    bl_idname = "export_fbx.cancel"
    bl_label  = "Cancel Export"

    def execute(self, context):
        if job:
            job.cancel_requested = True
        return {'FINISHED'}


class ExportJob:
    """One running export. Kept out of the scene so it's never saved in the .blend file.
    Holds names, because undo can replace the data blocks while the export runs."""

    def __init__(self, scene, obj, folder, action_names):
        self.scene_name       = scene.name
        self.object_name      = obj.name
        self.folder           = folder
        self.action_names     = action_names
        self.total            = len(action_names)
        self.current          = 0
        self.exported         = 0
        self.cancel_requested = False


job = None  # the running ExportJob, if any


class ExportAllActionsOperator(Operator):
    bl_idname = "export_fbx.actions"
    bl_label  = "Export All Actions"

    _timer = None

    # -------------------------------------------------------------------------
    # START — validate inputs and build the export list
    # -------------------------------------------------------------------------
    def _start(self, context):
        global job
        obj = context.view_layer.objects.active  # scripts don't always have context.object
        p   = context.scene.fbx_export

        if job:
            self.report({'ERROR'}, "An export is already running")
            return False

        if not obj or obj.type != 'ARMATURE':
            self.report({'ERROR'}, "Select an Armature")
            return False

        if not p.export_path:
            self.report({'ERROR'}, "Set an export directory")
            return False

        abs_path = bpy.path.abspath(p.export_path)
        if abs_path.startswith("//"):
            self.report({'ERROR'}, "Path could not be resolved — save your .blend file first.")
            return False

        sync_action_list(p)
        names = selected_action_names(p)
        if not names:
            self.report({'ERROR'}, "No actions selected")
            return False

        try:
            os.makedirs(abs_path, exist_ok=True)
        except OSError as e:
            self.report({'ERROR'}, f"Could not create the export directory: {e}")
            return False

        print(f"FBX Export: writing to -> {abs_path}")
        job = ExportJob(context.scene, obj, abs_path, names)
        return True

    # -------------------------------------------------------------------------
    # STEP — export the next action. Returns False if the export can't go on
    # -------------------------------------------------------------------------
    def _step(self, context):
        scene = context.scene
        obj   = scene.objects.get(job.object_name)
        if scene.name != job.scene_name or not obj or obj.type != 'ARMATURE':
            self.report({'ERROR'}, "The armature is gone or the scene changed")
            return False

        name = job.action_names[job.current]
        job.current += 1
        print(f"FBX Export: {job.current}/{job.total}  -  {name}")

        action = bpy.data.actions.get(name)
        try:
            if not action:
                raise RuntimeError("the action no longer exists")
            export_action(scene, obj, action, job.folder)
            job.exported += 1
        except Exception as e:
            self.report({'WARNING'}, f"Export failed: {name}: {e}")
        return True

    def _end(self, context):
        """Clear the job and return it."""
        global job
        if self._timer:
            context.window_manager.event_timer_remove(self._timer)
            self._timer = None
        ended, job = job, None
        self._redraw(context)
        return ended

    def _redraw(self, context):
        for window in context.window_manager.windows:
            for area in window.screen.areas:
                area.tag_redraw()

    def _finish(self, context):
        ended = self._end(context)
        self.report({'INFO'}, f"Exported {ended.exported}/{ended.total} actions")
        return {'FINISHED'}

    def _cancel(self, context):
        ended = self._end(context)
        self.report({'WARNING'}, f"Cancelled — exported {ended.exported}/{ended.total} actions")
        return {'CANCELLED'}

    # -------------------------------------------------------------------------
    # EXECUTE — called from a script: export everything in one go
    # -------------------------------------------------------------------------
    def execute(self, context):
        if not self._start(context):
            return {'CANCELLED'}
        while job.current < job.total:
            if not self._step(context):
                return self._cancel(context)
        return self._finish(context)

    # -------------------------------------------------------------------------
    # INVOKE / MODAL — called from the panel: export one action per timer tick,
    # so Blender can draw the progress bar in between
    # -------------------------------------------------------------------------
    def invoke(self, context, event):
        if not self._start(context):
            return {'CANCELLED'}
        wm = context.window_manager
        self._timer = wm.event_timer_add(0.001, window=context.window)
        wm.modal_handler_add(self)
        return {'RUNNING_MODAL'}

    def modal(self, context, event):
        if event.type == 'ESC' or job.cancel_requested:
            return self._cancel(context)

        if event.type != 'TIMER':
            return {'PASS_THROUGH'}

        if job.current >= job.total:
            return self._finish(context)

        if not self._step(context):
            return self._cancel(context)

        self._redraw(context)
        return {'RUNNING_MODAL'}

    def cancel(self, context):
        """Blender calls this when it stops the operator itself, e.g. on file load."""
        self._end(context)


# =============================================================================
# REGISTRATION
# =============================================================================

classes = [
    ActionItem,
    FBXExportSettings,
    FBXBULK_UL_actions,
    FBX_PT_export_main,
    FBX_PT_path,
    FBX_PT_transform,
    FBX_PT_geometry,
    FBX_PT_armature,
    FBX_PT_action_list,
    FBX_PT_export_button,
    RefreshActionListOperator,
    SelectActionsOperator,
    CancelExportOperator,
    ExportAllActionsOperator,
]


@bpy.app.handlers.persistent
def _on_file_load(filepath):
    """Auto-populate the action list when a file is opened."""
    sync_all_scenes()


def register():
    addon_utils.enable("io_scene_fbx", default_set=False)

    for cls in classes:
        bpy.utils.register_class(cls)

    bpy.types.Scene.fbx_export = PointerProperty(type=FBXExportSettings)
    bpy.app.handlers.load_post.append(_on_file_load)
    # Blender doesn't allow access to the open file while an add-on registers
    bpy.app.timers.register(sync_all_scenes, first_interval=0)


def unregister():
    if bpy.app.timers.is_registered(sync_all_scenes):
        bpy.app.timers.unregister(sync_all_scenes)
    bpy.app.handlers.load_post.remove(_on_file_load)
    del bpy.types.Scene.fbx_export

    for cls in reversed(classes):
        bpy.utils.unregister_class(cls)


if __name__ == "__main__":
    register()
