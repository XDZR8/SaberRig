# SPDX-License-Identifier: GPL-2.0-or-later
"""Profile-aware Build checkpoint transaction. No nested Undo, no delayed failure reload.
The worker and any restore run in the same main-thread timer callback. A failed
checkpoint never authorizes construction. The original project is not overwritten.
"""
import hashlib
import json
import os
import tempfile
from time import perf_counter
from pathlib import Path
from . import rig_integrity, rig_animation_preservation

_PENDING = None
_ACTIVE = None
_LAST = None
_RUNNING = False


def _matrix(value):
    if value is None:
        return None
    return [[round(float(v), 6) for v in row] for row in value]


def _name(value):
    return str(getattr(value, 'name_full', getattr(value, 'name', '')) or '')


def _curve(fc):
    return [str(fc.data_path), int(fc.array_index),
            [[[round(float(v), 6) for v in p.co],
              [round(float(v), 6) for v in getattr(p,'handle_left',())],
              [round(float(v), 6) for v in getattr(p,'handle_right',())],
              str(getattr(p,'interpolation',''))] for p in getattr(fc, 'keyframe_points', ())]]


def _action(action):
    if action is None:
        return None
    # Layered action channels in Blender 5.x; no legacy fcurves assumption.
    layers = []
    for layer in getattr(action, 'layers', ()):
        strips = []
        for strip in getattr(layer, 'strips', ()):
            strips.append([[int(getattr(bag, 'slot_handle', 0)), [_curve(fc) for fc in bag.fcurves]]
                           for bag in getattr(strip, 'channelbags', ())])
        layers.append([_name(layer), strips])
    return [_name(action), [[int(s.handle), str(s.identifier)] for s in getattr(action, 'slots', ())], layers,
            [_curve(fc) for fc in getattr(action, 'fcurves', ())] if not layers else []]


def snapshot(arm):
    """Verification sample, not a complete serialization of Blender state."""
    ad = getattr(arm, 'animation_data', None)
    tracks = []
    for track in getattr(ad, 'nla_tracks', ()):
        tracks.append([_name(track), bool(track.mute), [[_name(s), float(s.frame_start), float(s.frame_end),
                        _action(getattr(s, 'action', None))] for s in track.strips]])
    rows = dict(structure=rig_integrity.inspect(arm)['summary']['fingerprint'],
        rest=[[b.name, _matrix(getattr(b, 'matrix_local', None))] for b in sorted(arm.data.bones, key=lambda x:x.name)],
        pose=[[p.name, _matrix(getattr(p, 'matrix_basis', None)), str(getattr(p,'rotation_mode','')),
               bool(getattr(p, 'hide', False)), [[c.name, round(float(getattr(c,'influence',1)),6), bool(getattr(c,'mute',False))]
                for c in p.constraints]] for p in sorted(arm.pose.bones,key=lambda x:x.name)],
        action=_action(getattr(ad, 'action', None)), slot=int(getattr(ad,'action_slot_handle',0) or 0), nla=tracks,
        drivers=[[str(fc.data_path), int(fc.array_index), str(fc.driver.expression), bool(fc.mute)]
                 for fc in getattr(ad,'drivers',())], object_matrix=_matrix(getattr(arm,'matrix_world',None)))
    return hashlib.sha256(json.dumps(rows,sort_keys=True,ensure_ascii=False,allow_nan=False).encode()).hexdigest()


def file_digest(path):
    h = hashlib.sha256()
    with open(path,'rb') as f:
        if f.read(7) != b'BLENDER':
            raise RuntimeError('Checkpoint is not an uncompressed Blender file')
        f.seek(0)
        for block in iter(lambda:f.read(1024*1024), b''):
            h.update(block)
    return h.hexdigest()


class Transaction:
    def __init__(self, arm, original, frame_getter=None):
        self.arm_name = arm.name
        self.original = str(original)
        self.before = snapshot(arm)
        self.animation_before = (rig_animation_preservation.snapshot(arm)
                                 if rig_animation_preservation.has_animation(arm) else None)
        self.frame_getter = frame_getter
        self.frame_before = frame_getter() if frame_getter is not None else None
        self.path = None
        self.digest = None
        self.ready = False
        self.started = False
        self.result = None

    def checkpoint(self, save, current_path, current_snapshot, temp_root=None):
        # Keep recovery outside the project folder. Use the host's temporary
        # directory, not Blender's per-session directory, so recovery can
        # survive a Blender restart until the OS cleans temporary files.
        directory = tempfile.mkdtemp(prefix='SaberRig-Recovery-', dir=temp_root)
        self.path = Path(directory) / 'SaberRig-Recovery.blend'
        result = save(filepath=str(self.path), copy=True, compress=False, relative_remap=True, check_existing=False)
        if 'FINISHED' not in result:
            raise RuntimeError('Blender did not finish saving the checkpoint')
        self.digest = file_digest(self.path)
        if current_path() != self.original or current_snapshot() != self.before:
            raise RuntimeError('Saving the checkpoint changed the active file or rig; construction refused')
        self.ready = True

    def verify_animation(self, arm):
        if self.animation_before is None:
            return
        if arm is None or (self.frame_getter is not None and self.frame_getter() != self.frame_before):
            raise RuntimeError('R5 animation target or current frame changed')
        rig_animation_preservation.require_equal(self.animation_before, rig_animation_preservation.snapshot(arm))

    def begin(self):
        if not self.ready or self.started:
            raise RuntimeError('Build requires a valid checkpoint')
        self.started = True

    def cleanup(self):
        if self.path is None:
            return
        # Only the file in our newly created directory, and only if unchanged.
        if self.path.exists():
            if not self.digest or file_digest(self.path) != self.digest:
                raise RuntimeError('Checkpoint changed; retained instead of deleting')
            self.path.unlink()
        if not any(self.path.parent.iterdir()):
            self.path.parent.rmdir()

    def restore(self, load, lookup, current_path):
        if current_path() != self.original:
            raise RuntimeError('Active project changed during Build; automatic reload refused')
        if not self.ready or not self.digest or file_digest(self.path) != self.digest:
            raise RuntimeError('Checkpoint integrity mismatch; automatic reload refused')
        result = load(filepath=str(self.path), load_ui=False, use_scripts=False)
        if 'FINISHED' not in result:
            raise RuntimeError('Blender did not finish reloading the checkpoint')
        if os.path.normcase(os.path.abspath(current_path())) != os.path.normcase(os.path.abspath(self.path)):
            raise RuntimeError('Reloaded file path does not match the checkpoint')
        arm = lookup(self.arm_name)
        if arm is None or snapshot(arm) != self.before:
            raise RuntimeError('Reloaded checkpoint rig verification did not match')
        self.verify_animation(arm)

    def journal(self, status, error=''):
        return dict(status=status, profile=getattr(self, "profile", "UMA_MUSUME_MMD_HYBRID"), armature=self.arm_name, checkpoint=str(self.path) if self.path and self.path.is_file() else '',
                    original=self.original, checkpoint_sha256=self.digest, before_sample=self.before,
                    build=self.result, animation_before=self.animation_before, error=str(error))


def complete(tx, load, lookup, current_path, error='', can_restore=lambda: True):
    """Called after the worker operator has returned; never reload on preflight failure."""
    if not error and tx.result and tx.result.get('status') in ('COMPLETE','REVIEW') and tx.started:
        try:
            tx.verify_animation(lookup(tx.arm_name))
        except Exception as exc:
            error = str(exc)
            tx.result.update(status='INCOMPLETE', failed_stage='Animation preservation', error=error)
    if not error and tx.result and tx.result.get('status') in ('COMPLETE','REVIEW') and tx.started:
        status = 'COMMITTED'
        try:
            tx.cleanup()
        except Exception as exc:
            error = 'Checkpoint cleanup: ' + str(exc)
        return tx.journal(status, error)
    if not tx.started:
        # No reload before first write. Clean a verified checkpoint after an
        # ordinary preflight rejection, but retain it if state is uncertain.
        reason = error or (tx.result or {}).get('error','')
        if tx.ready and not error and tx.result:
            try:
                arm = lookup(tx.arm_name)
                if current_path() == tx.original and arm is not None and snapshot(arm) == tx.before:
                    tx.verify_animation(arm)
                    tx.cleanup()
            except Exception as exc:
                reason += ' | Checkpoint cleanup: ' + str(exc)
        return tx.journal('BLOCKED_BEFORE_BUILD', reason)
    reason = error or (tx.result or {}).get('error','Build did not complete')
    try:
        if not can_restore():
            raise RuntimeError('Active scene/window changed during Build; automatic reload refused')
        tx.restore(load, lookup, current_path)
        result = tx.journal('ROLLED_BACK_VERIFIED', reason)
    except Exception as exc:
        result = tx.journal('ROLLBACK_UNVERIFIED', reason + ' | ' + str(exc))
    # Keep both the checkpoint and journal; do not edit the recovered rig.
    if tx.path and tx.path.parent.is_dir():
        try:
            with (tx.path.parent / 'Build-Journal.json').open('x',encoding='utf-8') as f:
                json.dump(result,f,ensure_ascii=False,indent=2)
        except Exception as exc:
            print('SaberRig transaction journal write failed:', exc)
    return result


def _ptr(obj):
    return obj.as_pointer() if obj is not None else 0


def active():
    return _ACTIVE


def busy():
    return _PENDING is not None or _ACTIVE is not None or _RUNNING


def last(arm, filepath):
    if _LAST and _LAST['armature'] == arm.name and filepath in (_LAST['original'], _LAST['checkpoint']):
        return _LAST
    return None


def cancel_pending(bpy):
    global _PENDING
    if _PENDING is not None:
        if bpy.app.timers.is_registered(_PENDING):
            bpy.app.timers.unregister(_PENDING)
        _PENDING = None


def _quiet_context(ctx):
    return (not getattr(getattr(ctx,'screen',None),'is_animation_playing',False)
            and not getattr(getattr(ctx,'window_manager',None),'is_interface_locked',False))


def enqueue(bpy, context, arm, resolve, profile="UMA_MUSUME_MMD_HYBRID", *, read_only=None):
    """Schedule the entire transaction, not just rollback. No event-loop gap
    between worker completion and rollback; RNA is reacquired after file load."""
    global _PENDING, _LAST
    if busy():
        raise RuntimeError('A SaberRig Build transaction is already running')
    if context.window is None or context.mode not in ('OBJECT','POSE'):
        raise RuntimeError('Transactional Build requires Object or Pose Mode in a Blender window')
    if not _quiet_context(context):
        raise RuntimeError('Stop playback or other running jobs before Build')
    name = arm.name
    area_ptr, region_ptr = _ptr(context.area), _ptr(context.region)
    token = (_ptr(context.window), _ptr(context.scene), _ptr(context.view_layer), _ptr(arm),
             _ptr(context.view_layer.objects.active), str(bpy.data.filepath), str(context.mode))
    def run():
        global _PENDING, _ACTIVE, _LAST, _RUNNING
        _PENDING = None
        _RUNNING = True
        tx = None
        started_at = perf_counter()
        timings = {}
        fast_attempt = False
        try:
            ctx = bpy.context
            current = bpy.data.objects.get(name)
            actual = (_ptr(ctx.window), _ptr(ctx.scene), _ptr(ctx.view_layer), _ptr(current),
                      _ptr(ctx.view_layer.objects.active), str(bpy.data.filepath), str(ctx.mode))
            if (actual != token or current is None or _ptr(resolve(ctx)) != token[3]
                    or not _quiet_context(ctx) or _ptr(ctx.view_layer.objects.get(name)) != token[3]):
                raise RuntimeError('Build context changed before the transaction started; press Build again')
            if read_only is not None:
                fast_attempt = True
                frame = (getattr(ctx.scene, 'frame_current', None), getattr(ctx.scene, 'frame_subframe', None))
                probe_start = perf_counter()
                report = read_only(ctx, current, profile)
                timings['read_only_probe_ms'] = round((perf_counter()-probe_start)*1000, 3)
                # A non-None result is a completed read-only operation. No worker,
                # checkpoint, report ID-property, or Undo entry is authorized.
                if (_ptr(bpy.context.window), _ptr(bpy.context.scene), _ptr(bpy.context.view_layer),
                        _ptr(bpy.data.objects.get(name)), _ptr(bpy.context.view_layer.objects.active),
                        str(bpy.data.filepath), str(bpy.context.mode)) != token or frame != (
                        getattr(bpy.context.scene, 'frame_current', None), getattr(bpy.context.scene, 'frame_subframe', None)):
                    raise RuntimeError('Context or frame changed during read-only verification')
                if report is not None:
                    if (report.get('status') != 'COMPLETE' or
                            report.get('repeat_build', {}).get('status') != 'REUSED' or
                            report.get('structure_unchanged') is not True):
                        raise RuntimeError('Read-only Build could not verify reuse')
                    timings['total_ms'] = round((perf_counter()-started_at)*1000, 3)
                    _LAST = dict(status='READ_ONLY_VERIFIED', profile=profile, armature=name,
                                 original=token[5], checkpoint='', checkpoint_skipped=True,
                                 build=report, timings_ms=timings, error='')
                    print('SaberRig Build:', json.dumps(_LAST, ensure_ascii=False))
                    return None
                fast_attempt = False
            if any(getattr(img, 'is_dirty', False) for img in getattr(bpy.data, 'images', ())):
                raise RuntimeError('Save or pack modified image data before transactional Build')
            snapshot_start = perf_counter()
            tx = Transaction(current, bpy.data.filepath, frame_getter=lambda: (
                getattr(bpy.context.scene, 'frame_current', None), getattr(bpy.context.scene, 'frame_subframe', None)))
            timings['initial_snapshot_ms'] = round((perf_counter()-snapshot_start)*1000, 3)
            tx.profile = profile
            _ACTIVE = tx
            error = ''
            try:
                # Recover the originating editor for the worker's context. A
                # timer has no guaranteed area/region; stale editors fail closed.
                override = {'window':ctx.window}
                if area_ptr:
                    area = next((a for a in ctx.window.screen.areas if _ptr(a)==area_ptr),None)
                    if area is None:
                        raise RuntimeError('Originating editor changed; press Build again')
                    override['area'] = area
                    if region_ptr:
                        region = next((r for r in area.regions if _ptr(r)==region_ptr),None)
                        if region is None:
                            raise RuntimeError('Originating region changed; press Build again')
                        override['region'] = region
                with ctx.temp_override(**override):
                    checkpoint_start = perf_counter()
                    tx.checkpoint(bpy.ops.wm.save_as_mainfile, lambda:str(bpy.data.filepath),
                                  lambda:snapshot(current))
                    tx.verify_animation(current)
                    timings['checkpoint_ms'] = round((perf_counter()-checkpoint_start)*1000, 3)
                    worker_start = perf_counter()
                    result = bpy.ops.saberrig.build_uma_transaction_worker('EXEC_DEFAULT', True)
                    timings['worker_ms'] = round((perf_counter()-worker_start)*1000, 3)
                    if 'FINISHED' not in result and (tx.started or tx.result is None):
                        error = 'Build worker did not finish'
                override.clear()
            except Exception as exc:
                error = str(exc)
            # Never keep an RNA reference across a file reload.
            del current, ctx
            final_start = perf_counter()
            _LAST = complete(tx, lambda **kw:bpy.ops.wm.open_mainfile(**kw),
                             lambda n:bpy.data.objects.get(n), lambda:str(bpy.data.filepath), error,
                             can_restore=lambda: (_ptr(bpy.context.window),_ptr(bpy.context.scene))==token[:2])
            timings['finalize_ms'] = round((perf_counter()-final_start)*1000, 3)
            timings['total_ms'] = round((perf_counter()-started_at)*1000, 3)
            _LAST['timings_ms'] = timings
            print('SaberRig transaction:',json.dumps(_LAST,ensure_ascii=False))
        except Exception as exc:
            _LAST = tx.journal('BLOCKED_BEFORE_BUILD', str(exc)) if tx and not tx.started else dict(
                status='ROLLBACK_UNVERIFIED' if tx else ('READ_ONLY_UNVERIFIED' if fast_attempt else 'BLOCKED_BEFORE_BUILD'),profile=profile,armature=name,
                original=token[5],checkpoint=str(tx.path or '') if tx else '',error=str(exc))
            timings['total_ms'] = round((perf_counter()-started_at)*1000, 3)
            _LAST['timings_ms'] = timings
            print('SaberRig transaction:',json.dumps(_LAST,ensure_ascii=False))
        finally:
            _ACTIVE = None
            _RUNNING = False
        return None
    _LAST = None
    _PENDING = run
    try:
        bpy.app.timers.register(run, first_interval=0.0, persistent=False)
    except Exception:
        _PENDING = None
        raise
