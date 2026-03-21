bl_info = {
    "name": "FBX Action Exporter (Full Settings)",
    "author": "You",
    "version": (2, 3),
    "blender": (4, 0, 0),
    "location": "View3D > Sidebar > Armature Tools",
    "description": "Bulk FBX exporter for actions with progress bar and per-action selection",
    "category": "Import-Export",
}

import bpy
import os
import addon_utils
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

    def filter_items(self, context, data, propname):
        return [], []


# =============================================================================
# SYNC HELPER — rebuilds the collection to match bpy.data.actions
# =============================================================================

def sync_action_list(p):
    """Rebuild the action list from bpy.data.actions.
    Preserves existing enabled/disabled state."""
    all_actions    = sorted(bpy.data.actions, key=lambda a: a.name)
    current_names  = {a.name for a in all_actions}
    existing_names = {item.name for item in p.action_list}

    if current_names == existing_names:
        return

    enabled_map = {item.name: item.enabled for item in p.action_list}
    p.action_list.clear()
    for action in all_actions:
        item         = p.action_list.add()
        item.name    = action.name
        item.enabled = enabled_map.get(action.name, True)


# =============================================================================
# SETTINGS
# =============================================================================

class FBXExportSettings(PropertyGroup):
    export_path:       StringProperty(name="Export Path", subtype="DIR_PATH")
    action_list:       CollectionProperty(type=ActionItem)
    action_list_index: IntProperty(default=0)

    # Progress tracking (updated live during export)
    is_running:        BoolProperty(default=False)
    cancel_requested:  BoolProperty(default=False)
    current:           IntProperty(default=0)
    total_count:       IntProperty(default=0)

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

        if p.is_running:
            layout.progress(
                factor=p.current / max(p.total_count, 1),
                text=f"Exporting {p.current} / {p.total_count}"
            )
            layout.operator("export_fbx.cancel", text="Cancel", icon='X')
            return

        total   = len(p.action_list)
        enabled = sum(1 for item in p.action_list if item.enabled)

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
        context.scene.fbx_export.cancel_requested = True
        return {'FINISHED'}


class ExportAllActionsOperator(Operator):
    bl_idname = "export_fbx.actions"
    bl_label  = "Export All Actions"

    # -------------------------------------------------------------------------
    # INVOKE — validate inputs, build the action list, start the timer
    # -------------------------------------------------------------------------
    def invoke(self, context, event):
        obj = context.object
        p   = context.scene.fbx_export

        if not obj or obj.type != 'ARMATURE':
            self.report({'ERROR'}, "Select an Armature")
            return {'CANCELLED'}

        if not p.export_path:
            self.report({'ERROR'}, "Set an export directory")
            return {'CANCELLED'}

        abs_path = bpy.path.abspath(p.export_path)
        if abs_path.startswith("//"):
            self.report({'ERROR'}, "Path could not be resolved — save your .blend file first.")
            return {'CANCELLED'}

        os.makedirs(abs_path, exist_ok=True)
        print(f"FBX Export: writing to -> {abs_path}")

        if not obj.animation_data:
            obj.animation_data_create()

        # Build the export list from checked actions
        sync_action_list(p)
        enabled_names = {item.name for item in p.action_list if item.enabled}
        self._actions     = [a for a in bpy.data.actions if a.name in enabled_names]
        self._total       = len(self._actions)
        self._index       = 0
        self._exported    = 0
        self._export_path  = abs_path
        self._old_action   = obj.animation_data.action
        self._old_start    = context.scene.frame_start
        self._old_end      = context.scene.frame_end

        p.is_running  = True
        p.current     = 0
        p.total_count = self._total

        wm = context.window_manager
        self._timer = wm.event_timer_add(0.001, window=context.window)
        wm.modal_handler_add(self)
        return {'RUNNING_MODAL'}

    # -------------------------------------------------------------------------
    # MODAL — export one action per timer tick, then yield back to Blender
    # -------------------------------------------------------------------------
    def modal(self, context, event):
        if event.type == 'ESC':
            return self._cancel(context)

        if event.type != 'TIMER':
            return {'PASS_THROUGH'}

        if context.scene.fbx_export.cancel_requested:
            return self._cancel(context)

        if self._index >= self._total:
            return self._finish(context)

        obj    = context.object
        p      = context.scene.fbx_export
        action = self._actions[self._index]
        i      = self._index
        self._index += 1

        p.current = i + 1
        for window in context.window_manager.windows:
            for area in window.screen.areas:
                area.tag_redraw()
        print(f"FBX Export: {i + 1}/{self._total}  -  {action.name}")

        start = int(action.frame_range[0])
        end   = int(action.frame_range[1])

        # Set as the active action so the FBX exporter picks up only this one
        old_action = obj.animation_data.action
        obj.animation_data.action = action

        context.scene.frame_start = start
        context.scene.frame_end   = end
        filepath = os.path.join(self._export_path, f"{action.name}.fbx")

        try:
            bpy.ops.export_scene.fbx('EXEC_DEFAULT',
                filepath=filepath,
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
                bake_anim_use_all_actions=False,
                bake_anim_use_nla_strips=False,
            )
            self._exported += 1
        except Exception as e:
            self.report({'WARNING'}, f"Export failed: {action.name}: {e}")

        obj.animation_data.action = old_action
        return {'RUNNING_MODAL'}

    # -------------------------------------------------------------------------
    # FINISH / CANCEL / CLEANUP
    # -------------------------------------------------------------------------
    def _finish(self, context):
        self._cleanup(context)
        self.report({'INFO'}, f"Exported {self._exported}/{self._total} actions")
        return {'FINISHED'}

    def _cancel(self, context):
        self._cleanup(context)
        self.report({'WARNING'}, f"Cancelled — exported {self._exported}/{self._total} actions")
        return {'CANCELLED'}

    def cancel(self, context):
        self._cleanup(context)

    def _cleanup(self, context):
        context.window_manager.event_timer_remove(self._timer)
        obj = context.object
        if obj and obj.animation_data:
            obj.animation_data.action = self._old_action
        context.scene.frame_start = self._old_start
        context.scene.frame_end   = self._old_end
        p = context.scene.fbx_export
        p.is_running       = False
        p.cancel_requested = False
        for window in context.window_manager.windows:
            for area in window.screen.areas:
                area.tag_redraw()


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
    for scene in bpy.data.scenes:
        if hasattr(scene, "fbx_export"):
            sync_action_list(scene.fbx_export)


def register():
    addon_utils.enable("io_scene_fbx", default_set=False)

    for cls in classes:
        bpy.utils.register_class(cls)

    bpy.types.Scene.fbx_export = PointerProperty(type=FBXExportSettings)
    bpy.app.handlers.load_post.append(_on_file_load)


def unregister():
    bpy.app.handlers.load_post.remove(_on_file_load)
    del bpy.types.Scene.fbx_export

    for cls in reversed(classes):
        bpy.utils.unregister_class(cls)


if __name__ == "__main__":
    register()
