# SPDX-License-Identifier: GPL-2.0-or-later
"""Conservative UMA pose editing. No automatic keys or persistent handlers."""
import json, math, hashlib
from . import uma_precision_match as pm, uma_contact_lock, uma_animator_view, rig_transaction

LIBRARY = 'saberrig_uma_pose_library_v1'
COMPONENTS = {'BODY_CONTROLS','ARMS_FK','ARMS_IK','LEGS_FK','LEGS_IK','FINGER_CONTROLS','UMA_HAIR_FK','UMA_EAR_FK','UMA_TAIL_FK'}
FINGER_PROPS = ('fist','curl','spread','thumb_curl','thumb_spread','index_curl','middle_curl','ring_curl','pinky_curl')
PRESETS = {'OPEN': {}, 'FIST': {'fist':1.}, 'POINT': {'middle_curl':.85,'ring_curl':.85,'pinky_curl':.85,'thumb_curl':.45}, 'RELAXED': {'curl':.25,'thumb_curl':.15}}

def guard(context, arm):
    if not uma_animator_view.applies(arm) or not uma_animator_view.editable(arm) or arm.mode not in ('OBJECT','POSE'):
        raise RuntimeError('Use a local single-user UMA rig in Object or Pose Mode')
    if rig_transaction.busy() or getattr(getattr(context,'screen',None),'is_animation_playing',False) or getattr(context.scene,'is_nla_tweakmode',False):
        raise RuntimeError('Stop playback, leave NLA Tweak Mode and finish Build')
    if context.view_layer.objects.get(arm.name)!=arm: raise RuntimeError('Armature must be in the active View Layer')
    uma_contact_lock.require_released(arm)

def owned(pb):
    return bool(pb and pb.bone.get('saberrig_generated') and pb.bone.get('saberrig_kind')=='CTRL' and pb.bone.get('saberrig_component') in COMPONENTS and not pb.bone.use_deform)

def active(arm,pb):
    if not owned(pb): return False
    comp=pb.bone.get('saberrig_component'); side=pb.name.rsplit('.',1)[-1]
    if comp in ('ARMS_FK','ARMS_IK','LEGS_FK','LEGS_IK'):
        limb='arm' if comp.startswith('ARMS') else 'leg'
        return side in ('L','R') and arm.get(f'saberrig_{limb}_mode_{side}')==comp.rsplit('_',1)[-1]
    return True

def editable_control(arm,pb):
    return active(arm,pb) and not len(pb.constraints)

def values(m):
    result=[[float(x) for x in r] for r in m]
    if len(result)!=4 or any(len(r)!=4 for r in result) or not all(math.isfinite(x) for r in result for x in r): raise RuntimeError('Invalid affine matrix')
    if any(abs(a-b)>1e-6 for a,b in zip(result[-1],(0,0,0,1))): raise RuntimeError('Non-affine matrix')
    return result

def same(a,b,tol=1e-5):
    return all(math.isclose(x,y,abs_tol=tol,rel_tol=tol) for r,s in zip(values(a),values(b)) for x,y in zip(r,s))

def signature(arm, controls, *, scoped=False):
    rows=[]
    for pb in sorted(controls,key=lambda p:p.name):
        rows.append((pb.name,pb.bone.get('saberrig_component'),pb.bone.get('saberrig_source_bone'),pb.parent.name if pb.parent else '',values(pb.bone.matrix_local),pb.rotation_mode,pb.get('space',None)))
    modes=[arm.get(f'saberrig_{limb}_mode_{s}') for limb in ('arm','leg') for s in ('L','R')]
    return hashlib.sha256(json.dumps([rows,[] if scoped else modes],sort_keys=True,allow_nan=False).encode()).hexdigest()

def channel_guard(arm, controls):
    pm.require_unanimated_writes(arm,[pb.path_from_id() for pb in controls],set())

def apply_basis(arm, rows, update, properties=()):
    if not rows: raise RuntimeError('No compatible controls')
    controls=[pb for pb,m in rows]
    if len({p.name for p in controls})!=len(controls) or not all(editable_control(arm,p) for p in controls): raise RuntimeError('Unverified or constrained pose control')
    channel_guard(arm,controls)
    for pb,m in rows: values(m)
    props=list(properties)
    if any(p not in controls or k not in FINGER_PROPS or k not in p or not math.isfinite(float(v)) for p,k,v in props): raise RuntimeError("Invalid pose properties")
    previous=[(p,k,p[k]) for p,k,v in props]
    journal=pm.Journal(arm,controls,[],[])
    try:
        for pb,m in rows: pb.matrix_basis=m
        for p,k,v in props: p[k]=v
        update()
        if any(abs(float(p[k])-float(v))>1e-6 for p,k,v in props): raise RuntimeError("Property verification failed")
        if any(not same(pb.matrix_basis,m) for pb,m in rows): raise RuntimeError('Basis verification failed (unsupported shear or constraint)')
    except Exception as exc:
        try:
            for p,k,v in previous: p[k]=v
            journal.restore(update)
            if any(p[k]!=v for p,k,v in previous): raise RuntimeError("Property restore mismatch")
        except Exception as restore: raise RuntimeError(f'{exc}; RESTORE UNVERIFIED: {restore}') from exc
        raise RuntimeError(f'{exc}; restored') from exc
    return len(rows)

def opposite(name):
    return name[:-1]+('R' if name.endswith('.L') else 'L') if name.endswith(('.L','.R')) else None

def reflected_basis(source,target,Matrix):
    # Rest-axis conjugation: transform local deltas, not absolute posed positions.
    s=Matrix.Diagonal((-1.,1.,1.,1.))
    rs=source.bone.matrix_local.to_quaternion().to_matrix().to_4x4()
    rt=target.bone.matrix_local.to_quaternion().to_matrix().to_4x4()
    c=rt.inverted() @ s @ rs
    return c @ source.matrix_basis @ c.inverted()

def mirror(arm, direction, Matrix, update):
    if direction not in ('L','R','SWAP','FULL'): raise RuntimeError('Invalid mirror direction')
    rows=[]; props=[]
    for src in arm.pose.bones:
        other=opposite(src.name)
        if direction=='FULL' and src.bone.get('saberrig_component')=='BODY_CONTROLS' and other is None: other=src.name
        if not other or not active(arm,src) or (direction in ('L','R') and not src.name.endswith('.'+direction)): continue
        dst=arm.pose.bones.get(other)
        if not editable_control(arm,src) or not editable_control(arm,dst): continue
        if src.bone.get('saberrig_component')!=dst.bone.get('saberrig_component') or src.get('space',None)!=dst.get('space',None): continue
        sp,dp=src.parent,dst.parent
        if bool(sp)!=bool(dp) or (sp and dp and (opposite(sp.name) or sp.name)!=dp.name): continue
        a,b=float(src.bone.length),float(dst.bone.length)
        if min(a,b)<=1e-8 or abs(a-b)/max(a,b)>.1: continue
        # Reject non-mirrored rest axes/geometry in the armature X plane.
        h1,h2=src.bone.head_local,dst.bone.head_local; t1,t2=src.bone.tail_local,dst.bone.tail_local
        root=arm.pose.bones.get('SR_CTRL_Master')
        x=float(root.bone.head_local.x) if root else 0.
        def err(p,q): return math.sqrt((p.x+q.x-2*x)**2+(p.y-q.y)**2+(p.z-q.z)**2)
        if max(err(h1,h2),err(t1,t2))>max(a,b)*.15: continue
        rows.append((dst,reflected_basis(src,dst,Matrix)))
        if src.name.startswith("SR_CTRL_Fingers."):
            props.extend((dst,k,float(src[k])) for k in FINGER_PROPS if k in src and k in dst)
    return apply_basis(arm,rows,update,props)

def library(arm):
    raw=arm.get(LIBRARY,'{}')
    if not isinstance(raw,str) or len(raw)>8_000_000: raise RuntimeError('Invalid pose library')
    data=json.loads(raw)
    if not isinstance(data,dict): raise RuntimeError('Invalid pose library')
    return data

SCOPES = {'LEFT': 'Left hand', 'RIGHT': 'Right hand', 'UPPER': 'Upper body'}

def scoped_controls(arm, scope):
    result = []
    for pb in arm.pose.bones:
        if not editable_control(arm, pb):
            continue
        component = pb.bone.get('saberrig_component')
        role = str(pb.bone.get('saberrig_semantic_role', '')).lower().split('.')
        if scope is None:
            result.append(pb)
        elif scope == 'UPPER':
            if (component in {'ARMS_FK', 'ARMS_IK', 'FINGER_CONTROLS'} or
                    component == 'BODY_CONTROLS' and role[-1] in {'spine','chest','neck','head'}):
                result.append(pb)
        elif component == 'FINGER_CONTROLS' or role[0] in {'hand','hand_ik'}:
            side = 'l' if scope == 'LEFT' else 'r'
            if side in role or pb.name.lower().endswith('.' + side):
                result.append(pb)
    return result

def capture(arm,slot,scope=None):
    if scope is not None and (scope not in SCOPES or not isinstance(slot,str) or not slot.startswith(scope+'/') or not slot.split('/',1)[1].strip()):
        raise RuntimeError('Invalid partial pose name or scope')
    if scope is None and slot not in range(1,6): raise RuntimeError('Invalid pose slot')
    controls=scoped_controls(arm, scope)
    if not controls: raise RuntimeError('No compatible controls')
    data=library(arm)
    data[str(slot)]={'scope':scope,'signature':signature(arm,controls,scoped=scope is not None),'basis':{p.name:values(p.matrix_basis) for p in controls},'finger':{p.name:{k:float(p[k]) for k in FINGER_PROPS if k in p} for p in controls if p.name.startswith('SR_CTRL_Fingers.')}}
    payload=json.dumps(data,allow_nan=False,separators=(',',':'))
    if len(payload)>8_000_000: raise RuntimeError('Pose library size limit')
    arm[LIBRARY]=payload
    return len(controls)

def recall(arm,slot,Matrix,update,blend=1.):
    if not math.isfinite(blend) or not 0<blend<=1: raise RuntimeError("Invalid pose blend")
    entry=library(arm).get(str(slot))
    if not isinstance(entry,dict): raise RuntimeError('Empty pose slot')
    scope=entry.get('scope')
    if scope is not None and (scope not in SCOPES or not str(slot).startswith(scope+'/')):
        raise RuntimeError('Invalid partial pose')
    controls=scoped_controls(arm, scope)
    if entry.get('signature')!=signature(arm,controls,scoped=scope is not None) or set(entry['basis'])!={p.name for p in controls}: raise RuntimeError('Pose slot incompatible with current rig/modes/spaces')
    props=[]
    for name,row in entry.get('finger',{}).items():
        pb=arm.pose.bones.get(name)
        if not pb or not name.startswith('SR_CTRL_Fingers.') or not isinstance(row,dict): raise RuntimeError('Invalid finger pose entry')
        for k,v in row.items():
            if k not in FINGER_PROPS or k not in pb: raise RuntimeError('Invalid finger property')
            props.append((pb,k,float(pb[k])+(float(v)-float(pb[k]))*blend))
    rows=[]
    for p in controls:
        goal=Matrix(entry['basis'][p.name]); values(goal)
        rows.append((p,goal if blend==1. else p.matrix_basis.lerp(goal,blend)))
    return apply_basis(arm,rows,update,props)

def finger_preset(arm,side,preset,update):
    if side not in ('L','R','BOTH') or preset not in PRESETS: raise RuntimeError('Invalid finger preset')
    controls=[arm.pose.bones.get('SR_CTRL_Fingers.'+s) for s in (('L','R') if side=='BOTH' else (side,))]
    if any(not owned(p) or p.bone.get('saberrig_component')!='FINGER_CONTROLS' or any(k not in p for k in FINGER_PROPS) for p in controls): raise RuntimeError('Missing canonical finger controls')
    channel_guard(arm,controls)
    old=[(p,k,p[k]) for p in controls for k in FINGER_PROPS]
    try:
        for p,k,_ in old: p[k]=PRESETS[preset].get(k,0.)
        update()
        if any(abs(float(p[k])-PRESETS[preset].get(k,0.))>1e-6 for p,k,_ in old): raise RuntimeError('Finger value mismatch')
    except Exception:
        for p,k,v in old: p[k]=v
        update()
        if any(p[k]!=v for p,k,v in old): raise RuntimeError('RESTORE UNVERIFIED')
        raise
    return len(controls)

def verified_space(arm,ctrl,space_index,key,space,sources,length,update):
    if not owned(ctrl) or len(ctrl.constraints) or 'space' not in ctrl: raise RuntimeError('Invalid space control')
    if ctrl['space']==space_index: return 'UNCHANGED'
    channel_guard(arm,[ctrl]); pm.require_unanimated_writes(arm,[],{'["'+key+'"]'})
    old=ctrl['space']; matrix=ctrl.matrix.copy(); refs=pm._sample(sources)
    journal=pm.Journal(arm,[ctrl],[],[key])
    try:
        ctrl['space']=space_index; arm[key]=space; update(); ctrl.matrix=matrix; update()
        error=pm.measure(refs,pm._sample(sources),length)
        if ctrl['space']!=space_index or arm.get(key)!=space or error['score']>1 or pm.measure({ctrl.name:matrix},{ctrl.name:ctrl.matrix},length)['score']>1: raise RuntimeError('Space switch outside pose tolerance')
    except Exception as exc:
        try:
            ctrl['space']=old; journal.restore(update)
            if ctrl['space']!=old or pm.measure(refs,pm._sample(sources),length)['score']>1: raise RuntimeError('Pose restore mismatch')
        except Exception as restore: raise RuntimeError(f'{exc}; RESTORE UNVERIFIED: {restore}') from exc
        raise RuntimeError(f'{exc}; restored') from exc
    return 'MATCHED'


def realign_pole(arm,pole,position,sources,length,update):
    if not editable_control(arm,pole): raise RuntimeError('Unverified pole')
    channel_guard(arm,[pole]); refs=pm._sample(sources); journal=pm.Journal(arm,[pole],[],[])
    goal=pole.matrix.copy(); goal.translation=position
    try:
        pole.matrix=goal; update()
        if pm.measure(refs,pm._sample(sources),length)['score']>1 or not same(pole.matrix,goal): raise RuntimeError('Pole realignment outside tolerance')
    except Exception as exc:
        try:
            journal.restore(update)
            if pm.measure(refs,pm._sample(sources),length)['score']>1: raise RuntimeError('Pose restore mismatch')
        except Exception as restore: raise RuntimeError(f'{exc}; RESTORE UNVERIFIED: {restore}') from exc
        raise RuntimeError(f'{exc}; restored') from exc
    return 'MATCHED'
