# SPDX-License-Identifier: GPL-2.0-or-later
"""One-click UMA build status and read-only animator integrity checks."""
from time import perf_counter
from . import uma_animator_view as view, uma_rig_colors as colors
from . import uma_animator_collections as collections, uma_hybrid_secondary as hybrid

REPORT = 'saberrig_uma_a8_build_report'
CORE = (
    ('Body / COG', 'saberrig_body_built', 'BODY_CONTROLS'),
    ('Arms FK', 'saberrig_arms_fk_built', 'ARMS_FK'),
    ('Arms IK', 'saberrig_arms_ik_built', 'ARMS_IK'),
    ('Legs FK', 'saberrig_legs_fk_built', 'LEGS_FK'),
    ('Legs IK', 'saberrig_legs_ik_built', 'LEGS_IK'),
    ('Fingers', 'saberrig_fingers_built', 'FINGER_CONTROLS'),
    ('Animation Spaces', 'saberrig_animation_spaces_built', 'ANIMATION_SPACES'),
)


def missing_space_dependencies(arm):
    """Explain A8's conservative guard without inferring completion flags."""
    if not arm.get('saberrig_animation_spaces_built'):
        return []
    result = []
    for title, flag, comp in CORE[:5]:
        owned = sum(bool(b.get('saberrig_generated')) and b.get('saberrig_component') == comp
                    for b in arm.data.bones)
        if not arm.get(flag):
            result.append(f'{title} (flag missing; {owned} owned bones)')
        elif not owned:
            result.append(f'{title} (flag set; no owned bones)')
    return result


def guard(arm, detected, *, recovery_flags=(), recovery_bones=None, legacy_body=False):
    if arm is None or getattr(arm, 'type', None) != 'ARMATURE' or detected != view.PROFILE:
        raise RuntimeError('Build SaberRig (UMA) requires a detected Uma Musume armature')
    if not view.editable(arm) or arm.mode not in ('OBJECT', 'POSE'):
        raise RuntimeError('Use a local single-user armature outside Edit Mode')
    registered = arm.get('saberrig_profile_id')
    if registered and registered != view.PROFILE:
        raise RuntimeError('Existing registered profile is not UMA; inspect before building')
    if arm.get(view.MODE_KEY) == 'TECHNICAL' or view.COLLECTION_KEY in arm.data:
        raise RuntimeError('Leave Technical View before Build SaberRig')
    if any(c.is_solo for c in arm.data.collections_all):
        raise RuntimeError('Clear Bone Collection Solo before Build SaberRig')
    recovery_bones = recovery_bones or {}
    if any(b.name.startswith(('SR_CTRL_', 'SR_MCH_')) and not b.get('saberrig_generated')
           and b.name not in recovery_bones for b in arm.data.bones):
        raise RuntimeError('Unowned SaberRig-style bone names found; inspect before building')
    if set(recovery_flags) - {flag for _, flag, _ in CORE[:5]}:
        raise RuntimeError('Invalid recovery marker')
    missing = [reason for reason in missing_space_dependencies(arm)
               if not any(reason.startswith(title + ' (flag missing;') and flag in recovery_flags
                          for title, flag, _ in CORE[:5])]
    if legacy_body:
        if arm.get('saberrig_body_built') or any(b.get('saberrig_component') == 'BODY_CONTROLS' or b.name.startswith('SR_MCH_Body_') for b in arm.data.bones):
            raise RuntimeError('Legacy Body migration: body is not wholly absent')
        missing = [reason for reason in missing if reason != 'Body / COG (flag missing; 0 owned bones)']
    if missing:
        raise RuntimeError('Existing Animation Spaces: incomplete core: ' + '; '.join(missing) + '. Refresh Rig Widgets is safe; inspect before rebuilding.')
    for _, flag, comp in CORE + (('Secondary Motion', 'saberrig_wiggle_built', 'SECONDARY_WIGGLE'),):
        owned = any(b.get('saberrig_generated') and b.get('saberrig_component') == comp for b in arm.data.bones)
        if bool(arm.get(flag) or flag in recovery_flags) != owned:
            raise RuntimeError('Inconsistent build metadata for ' + comp + '; inspect before rebuilding')
    for family, mod in hybrid.FAMILIES.items():
        if bool(arm.get(mod.BUILT)) != any(mod.is_owned(b) for b in arm.data.bones):
            raise RuntimeError('Inconsistent FK metadata for ' + family)
        if arm.get(mod.BUILT):
            mod.installed(arm)


def family_sources(arm, family):
    mod = hybrid.FAMILIES[family]
    predicate = getattr(mod, 'is_' + family.lower())
    return {b.name for b in arm.data.bones if predicate(b)}


def audit(arm, *, full=False):
    """Return (severity, code, message, bone) rows; never modify the armature."""
    if not view.applies(arm):
        return []
    issues = []
    def add(severity, code, message, bone=''):
        issues.append((severity, code, message, bone))
    if full:
        for title, flag, comp in CORE:
            if not arm.get(flag) or not any(b.get('saberrig_generated') and b.get('saberrig_component') == comp for b in arm.data.bones):
                add('ERROR', 'UMA_CORE_INCOMPLETE', title + ' is missing or incomplete')
        if arm.get('saberrig_fingers_mode') != 'HYBRID_FK_PROCEDURAL':
            add('ERROR', 'UMA_FINGERS_NOT_HYBRID', 'Hybrid Finger FK is not installed')
    if arm.get(view.MODE_KEY) == 'CONTROLS':
        shaped = view.visible_names(arm)
        if not shaped:
            add('ERROR', 'UMA_NO_SHAPES', 'Animator View contains no custom shapes')
        for b in arm.data.bones:
            if view.is_hidden(arm, b) != (b.name not in shaped):
                add('WARN', 'UMA_VIEW_FILTER_MISMATCH', 'Bone visibility differs from Animator View; refresh the view', b.name)
    for pb in arm.pose.bones:
        if colors._eligible(pb):
            if arm.get(colors.STATE, True) and colors.BACKUP not in pb:
                add('WARN', 'UMA_COLOR_NOT_APPLIED', 'Semantic color has no restoration snapshot; apply colors', pb.name)
            if full and collections.category(pb) is not None:
                if not any(c.get(collections.OWNER) == collections.category(pb) for c in pb.bone.collections):
                    add('WARN', 'UMA_COLLECTION_CUSTOM_OR_UNSYNCED', 'Control has custom or unsynchronized collection membership', pb.name)
    for family, mod in hybrid.FAMILIES.items():
        native = family_sources(arm, family)
        if not arm.get(mod.BUILT):
            if full and native:
                add('WARN', 'UMA_FK_NOT_BUILT', family + ': native segments exist but no FK was built')
            continue
        try:
            rows = mod.installed(arm)
        except Exception as exc:
            add('ERROR', 'UMA_FK_LINK_INVALID', family + ': ' + str(exc))
            continue
        mode = arm.get(mod.MODE)
        if mode not in mod.MODES:
            add('ERROR', 'UMA_FK_MODE_INVALID', family + ': unknown FK mode')
            continue
        skipped = native - {s.name for s, _, _ in rows}
        if skipped:
            add('WARN', 'UMA_FK_SEGMENTS_SKIPPED', f'{family}: {len(skipped)} native segments without manual FK')
        unpaired = 0
        for source, ctrl, fk in rows:
            if abs(float(fk.influence) - float(mode != 'SECONDARY')) > 1e-5:
                add('ERROR', 'UMA_FK_INFLUENCE', family + ': FK influence disagrees with mode', source.name)
            if ctrl.custom_shape is None:
                add('ERROR', 'UMA_FK_SHAPE_MISSING', family + ': missing custom shape', ctrl.name)
            dynamics = [c for c in source.constraints if mod._valid_wiggle(arm, source.name, c)]
            if not dynamics:
                unpaired += 1
                continue
            if len(dynamics) != 1:
                add('ERROR', 'UMA_DYNAMIC_DUPLICATE', family + ': multiple owned dynamic links', source.name)
                continue
            dyn = dynamics[0]
            expected = (mode != 'MANUAL' and bool(arm.get('saberrig_wiggle_enabled', True))
                        and bool(arm.get('saberrig_wiggle_family_' + family, True)))
            if abs(float(dyn.influence) - float(expected)) > 1e-5:
                add('ERROR', 'UMA_DYNAMIC_INFLUENCE', family + ': dynamic influence disagrees with mode or switches', source.name)
            if mode == 'HYBRID':
                names = [c.name for c in source.constraints]
                if (hybrid.pair(arm, source, dyn, family) is None or dyn.mix_mode != 'AFTER'
                        or names.index(fk.name) >= names.index(dyn.name)):
                    add('ERROR', 'UMA_HYBRID_ORDER_INVALID', family + ': additive FK/dynamic link or order invalid', source.name)
            elif dyn.mix_mode != 'REPLACE':
                add('ERROR', 'UMA_DYNAMIC_MODE_INVALID', family + ': legacy dynamic mix mode invalid', source.name)
        if unpaired and mode != 'MANUAL':
            add('WARN', 'UMA_DYNAMIC_UNPAIRED', f'{family}: {unpaired} FK segments have no secondary link')
    return issues


def run_stages(stages):
    """Execute in dependency order, stop on a failing stage, retain the journal."""
    report = {'status': 'COMPLETE', 'stages': [], 'warnings': []}
    for name, callback in stages:
        started = perf_counter()
        try:
            status, detail, warnings = callback()
            report['stages'].append({'name': name, 'status': status, 'detail': str(detail), 'elapsed_ms': round((perf_counter()-started)*1000, 3)})
            report['warnings'].extend(str(w) for w in warnings)
        except Exception as exc:
            report.update(status='INCOMPLETE', failed_stage=name, error=str(exc))
            report['stages'].append({'name': name, 'status': 'FAILED', 'detail': str(exc), 'elapsed_ms': round((perf_counter()-started)*1000, 3)})
            break
    if report['status'] == 'COMPLETE' and report['warnings']:
        report['status'] = 'REVIEW'
    return report
