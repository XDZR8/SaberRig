# SPDX-License-Identifier: GPL-2.0-or-later
"""UMA close-up selection, native facial sliders and named partial poses."""
import re
import unicodedata
import bpy
from mathutils import Matrix
from . import engine, uma_animator_view as view, uma_pose_tools as poses

def target(context):
    return engine._resolve_armature(context, context.scene.saberrig_state)

class SR_OT_HeadFocus(bpy.types.Operator):
    bl_idname = 'saberrig.head_focus'
    bl_label = 'Head detail'
    bl_options = {'UNDO'}
    action: bpy.props.StringProperty()

    def execute(self, context):
        arm = target(context)
        try:
            if not view.applies(arm) or not view.editable(arm) or arm.mode not in {'OBJECT','POSE'}:
                raise RuntimeError('Select a local UMA rig outside Edit Mode')
            if self.action == 'RESTORE':
                view.restore_isolation(arm)
            elif self.action == 'ISOLATE':
                selected = context.active_pose_bone
                if selected is None or selected.id_data != arm:
                    raise RuntimeError('Select a hair control in Pose Mode')
                view.isolate_chain(arm, selected)
            elif self.action in view.FAMILIES:
                view.toggle_family(arm, self.action)
            else:
                raise RuntimeError('Unknown head filter')
        except (RuntimeError, ValueError) as exc:
            self.report({'WARNING'},str(exc))
            return {'CANCELLED'}
        return {'FINISHED'}

class SR_OT_PartialPose(bpy.types.Operator):
    bl_idname = 'saberrig.partial_pose'
    bl_label = 'Partial pose'
    bl_options = {'UNDO'}
    operation: bpy.props.EnumProperty(items=[('SAVE','Save',''),('LOAD','Recall','')])
    scope: bpy.props.EnumProperty(items=[(k,v,'') for k,v in poses.SCOPES.items()])
    pose_name: bpy.props.StringProperty(name='Pose name',maxlen=64)

    def invoke(self,context,event):
        if self.operation == 'SAVE':
            return context.window_manager.invoke_props_dialog(self)
        return self.execute(context)

    def draw(self,context):
        self.layout.prop(self,'scope',text='Controls')
        self.layout.prop(self,'pose_name')

    def execute(self,context):
        arm = target(context)
        try:
            poses.guard(context,arm)
            name = self.pose_name.strip()
            if not name:
                raise RuntimeError('Enter a pose name')
            key = self.scope + '/' + name
            if self.operation == 'SAVE':
                if key in poses.library(arm):
                    raise RuntimeError('This name is already in use for this scope')
                poses.capture(arm,key,self.scope)
            else:
                poses.recall(arm,key,Matrix,context.view_layer.update)
        except (RuntimeError, ValueError, KeyError) as exc:
            self.report({'WARNING'},str(exc))
            return {'CANCELLED'}
        return {'FINISHED'}

def face_keys(arm, objects):
    seen = set()
    for obj in objects:
        if obj.type != 'MESH':
            continue
        keys = obj.data.shape_keys
        if not keys or keys in seen or not keys.use_relative or obj.find_armature() != arm:
            continue
        seen.add(keys)
        yield obj, keys

def category(name):
    name = unicodedata.normalize('NFKC',name).casefold()
    if any(w in name for w in ('brow','mayu','眉','困る','きりっ','真面目')):
        return 'Brows'
    if any(w in name for w in ('blink','wink','eye','まばたき','瞬き','ウィンク','ウインク','目','笑い','瞳','びっくり')):
        return 'Eyes'
    if (re.search(r'(?:^|[^a-z])(?:a|i|u|e|o)(?:$|[^a-z])', name)
            or any(w in name for w in ('mouth','viseme','lip','kuti','kuchi','口','にやり','叫び','ぺろっ'))
            or re.fullmatch(r'[あいうえお](?:[.0-9左右_-])*',name.strip())):
        return 'Mouth'
    return 'Other shape keys'

def draw_face(layout, arm, objects, *, context=None):
    from .uma_face_board import editable
    found = False
    for obj, keys in face_keys(arm, objects):
        found = True
        layout.label(text=obj.name,icon='MESH_DATA')
        groups = {}
        for block in keys.key_blocks:
            if block != keys.reference_key:
                groups.setdefault(category(block.name),[]).append(block)
        driven = {fc.data_path for fc in keys.animation_data.drivers} if keys.animation_data else set()
        for label in ('Eyes','Brows','Mouth','Other shape keys'):
            if label not in groups:
                continue
            header, body = layout.panel('saberrig_face_'+str(keys.as_pointer())+label,
                                   default_closed=label=='Other shape keys')
            header.label(text=label)
            if body is None:
                continue
            for block in groups[label]:
                row = body.row(align=True)
                is_driven = block.path_from_id('value') in driven
                row.enabled = editable(context, keys, block) if context else not is_driven and keys.is_editable
                row.prop(block,'value',text=block.name,slider=True)
                if is_driven:
                    row.label(text='',icon='DRIVER')
    if not found:
        layout.label(text='No relative shape keys on this rig',icon='INFO')
