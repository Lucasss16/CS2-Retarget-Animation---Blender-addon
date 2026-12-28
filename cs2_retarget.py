bl_info = {
    "name": "CS2 Retarget",
    "author": "Claude",
    "version": (1, 2, 0),
    "blender": (4, 0, 0),
    "location": "View3D > Barra lateral (N) > CS2 Retarget",
    "description": "Importa animações do CS2 (glTF, Temperance) e passa-as para outro esqueleto",
    "category": "Animation",
}

import re

import bpy
from bpy.props import (BoolProperty, CollectionProperty, IntProperty,
                       PointerProperty, StringProperty)
from bpy_extras.io_utils import ImportHelper
from mathutils import Matrix, Quaternion, Vector


# ------------------------------------------------------------
# Nomes de ossos
# ------------------------------------------------------------

def clean(name):
    name = re.sub(r"\.\d{3}$", "", name)      # sufixos .001
    name = name.split(":")[-1]                # prefixos tipo mixamorig:
    return re.sub(r"[^a-z0-9]", "", name.lower())


def build_aliases():
    """Nomes Mixamo -> nomes CS2 (já limpos)."""
    table = {"hips": "pelvis", "spine": "spine0", "spine1": "spine1",
             "spine2": "spine2", "neck": "neck0", "head": "head0"}
    for side, s in (("left", "l"), ("right", "r")):
        table.update({
            side + "shoulder": "clavicle" + s,
            side + "arm": "armupper" + s,
            side + "forearm": "armlower" + s,
            side + "hand": "hand" + s,
            side + "upleg": "legupper" + s,
            side + "leg": "leglower" + s,
            side + "foot": "ankle" + s,
            side + "toebase": "ball" + s,
        })
        for finger in ("thumb", "index", "middle", "ring", "pinky"):
            for i in range(1, 4):
                table[f"{side}hand{finger}{i}"] = f"finger{finger}{i - 1}{s}"
    return table


ALIASES = build_aliases()


def key_of(name):
    c = clean(name)
    # "mixamorig:Spine" só é alias se o nome não for já um nome CS2
    return ALIASES.get(c, c)


def child_key(key):
    """Osso que define a direção de cada membro (para corrigir T-pose / A-pose)."""
    m = re.match(r"^(clavicle|armupper|armlower|hand|legupper|leglower|ankle)([lr])$", key)
    if m:
        part, s = m.groups()
        nxt = {"clavicle": "armupper", "armupper": "armlower", "armlower": "hand",
               "hand": "fingermiddle0", "legupper": "leglower",
               "leglower": "ankle", "ankle": "ball"}[part]
        return nxt + s
    m = re.match(r"^(finger[a-z]+)(\d)([lr])$", key)
    if m:
        return f"{m.group(1)}{int(m.group(2)) + 1}{m.group(3)}"
    return None


def match_count(src, tgt):
    keys = {key_of(b.name) for b in src.data.bones}
    return sum(key_of(b.name) in keys for b in tgt.data.bones)


def best_source(objects, tgt):
    """O esqueleto animado que melhor corresponde ao corpo (não o da arma)."""
    rigs = [o for o in objects if o.type == "ARMATURE" and o != tgt
            and o.animation_data and o.animation_data.action]

    def score(o):
        return (match_count(o, tgt) if tgt else 0,
                any(key_of(b.name) == "pelvis" for b in o.data.bones),
                len(o.data.bones))

    return max(rigs, key=score, default=None)


# ------------------------------------------------------------
# Propriedades
# ------------------------------------------------------------

def is_armature(_self, obj):
    return obj.type == "ARMATURE"


class CS2RT_Pair(bpy.types.PropertyGroup):
    target: StringProperty(name="Personagem")
    source: StringProperty(name="CS2")


class CS2RT_Settings(bpy.types.PropertyGroup):
    source: PointerProperty(name="Animação CS2", type=bpy.types.Object, poll=is_armature)
    target: PointerProperty(name="Personagem", type=bpy.types.Object, poll=is_armature)
    pairs: CollectionProperty(type=CS2RT_Pair)
    index: IntProperty()
    fix_rest: BoolProperty(
        name="Corrigir T-pose / A-pose", default=True,
        description="Compensa diferenças na pose de descanso dos braços, pernas e dedos")
    weapon_follow: BoolProperty(
        name="Arma segue a mão direita", default=True,
        description="Posiciona o osso wpn em relação à mão direita")
    mute_constraints: BoolProperty(
        name="Desligar constraints nos ossos", default=True,
        description="IK e outras constraints sobrepõem-se à animação")
    fps: IntProperty(
        name="FPS da animação", default=30, min=1, max=240,
        description="FPS usado na cena ao importar e ao ligar a animação")
    weapon: PointerProperty(name="Arma / faca", type=bpy.types.Object)
    weapon_bone: StringProperty(name="Osso", description="Vazio = usa o osso wpn")
    weapon_snap: BoolProperty(
        name="Encaixar no osso", default=True,
        description="Desliga se já posicionaste a arma à mão")
    weapon_tip: BoolProperty(
        name="Apontar para wpnTip (faca)", default=False,
        description="Roda a lâmina na direção do osso wpnTip")


# ------------------------------------------------------------
# Operadores
# ------------------------------------------------------------

class CS2RT_OT_import(bpy.types.Operator, ImportHelper):
    bl_idname = "cs2rt.import_anim"
    bl_label = "Importar animação CS2"
    bl_options = {"REGISTER", "UNDO"}

    filter_glob: StringProperty(default="*.gltf;*.glb", options={"HIDDEN"})

    def execute(self, context):
        before = set(bpy.data.objects)
        render = context.scene.render
        fps = context.scene.cs2rt.fps
        render.fps, render.fps_base = fps, 1.0   # antes de importar
        try:
            bpy.ops.import_scene.gltf(filepath=self.filepath, bone_heuristic="TEMPERANCE")
        except RuntimeError as err:
            self.report({"ERROR"}, str(err))
            return {"CANCELLED"}
        rigs = [o for o in bpy.data.objects if o not in before and o.type == "ARMATURE"]
        if not rigs:
            self.report({"ERROR"}, "O ficheiro não trouxe nenhum esqueleto")
            return {"CANCELLED"}
        for rig in rigs:
            rig["cs2rt_fps"] = fps
        st = context.scene.cs2rt
        st.source = (best_source(rigs, st.target)
                     or max(rigs, key=lambda o: len(o.data.bones)))
        self.report({"INFO"}, f"Importado: {st.source.name}")
        return {"FINISHED"}


class CS2RT_OT_automap(bpy.types.Operator):
    bl_idname = "cs2rt.automap"
    bl_label = "Mapear ossos automaticamente"
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        st = context.scene.cs2rt
        if st.target:
            current = match_count(st.source, st.target) if st.source else 0
            if current < 5:  # provavelmente ficou escolhido o esqueleto da arma
                best = best_source(context.scene.objects, st.target)
                if best and match_count(best, st.target) > current:
                    st.source = best
                    self.report({"WARNING"}, f"Animação CS2 mudada para '{best.name}'")
        if not st.source or not st.target or st.source == st.target:
            self.report({"ERROR"}, "Escolhe dois esqueletos diferentes")
            return {"CANCELLED"}
        exact, loose = {}, {}
        for b in st.source.data.bones:
            exact.setdefault(clean(b.name), b.name)
            loose.setdefault(key_of(b.name), b.name)
        st.pairs.clear()
        found = 0
        for b in st.target.data.bones:
            pair = st.pairs.add()
            pair.target = b.name
            pair.source = exact.get(clean(b.name)) or loose.get(key_of(b.name), "")
            found += bool(pair.source)
        self.report({"INFO"}, f"{found} de {len(st.pairs)} ossos ligados")
        return {"FINISHED"}


def hierarchy(arm):
    """Ossos com os pais sempre antes dos filhos."""
    order, stack = [], [b for b in arm.data.bones if not b.parent]
    while stack:
        bone = stack.pop(0)
        order.append(bone)
        stack.extend(bone.children)
    return order


def alignment(src, tgt, mapping):
    """Rotação que leva a orientação do esqueleto CS2 à do personagem."""
    by_key = {key_of(t): (t, s) for t, s in mapping.items()}
    needed = ("pelvis", "head0", "legupperl", "legupperr")
    if not all(k in by_key for k in needed):
        return Quaternion()

    def frame(obj, names):
        p = {k: obj.matrix_world @ obj.data.bones[n].head_local for k, n in names.items()}
        up = (p["head0"] - p["pelvis"]).normalized()
        side = p["legupperl"] - p["legupperr"]
        side = (side - up * side.dot(up)).normalized()
        return Matrix((side, up.cross(side), up)).transposed()

    ft = frame(tgt, {k: by_key[k][0] for k in needed})
    fs = frame(src, {k: by_key[k][1] for k in needed})
    return (ft @ fs.transposed()).to_quaternion()


def size_ratio(src, tgt, mapping):
    """Proporção de altura (personagem / CS2)."""
    by_key = {key_of(t): (t, s) for t, s in mapping.items()}

    def dist(obj, a, b):
        bones = obj.data.bones
        return (obj.matrix_world @ bones[a].head_local
                - obj.matrix_world @ bones[b].head_local).length

    for low in ("anklel", "leglowerl", "spine0"):
        if "head0" in by_key and low in by_key:
            (th, sh), (tl, sl) = by_key["head0"], by_key[low]
            d = dist(src, sh, sl)
            if d > 1e-6:
                return dist(tgt, th, tl) / d
    return 1.0


def rest_corrections(src, tgt, mapping, align):
    by_key = {key_of(t): (t, s) for t, s in mapping.items()}
    result = {}
    for bone in hierarchy(tgt):
        name = bone.name
        if name not in mapping:
            continue
        key = key_of(name)
        nxt = child_key(key)
        if nxt and nxt in by_key:
            t_child, s_child = by_key[nxt]
            sm, tm = src.matrix_world, tgt.matrix_world
            d_src = sm @ src.data.bones[s_child].head_local - sm @ src.data.bones[mapping[name]].head_local
            d_tgt = tm @ tgt.data.bones[t_child].head_local - tm @ bone.head_local
            if d_src.length > 1e-6 and d_tgt.length > 1e-6:
                result[name] = d_tgt.rotation_difference(align @ d_src)
        elif key.startswith("finger") and bone.parent and bone.parent.name in result:
            result[name] = result[bone.parent.name]
    return result


class CS2RT_OT_bake(bpy.types.Operator):
    bl_idname = "cs2rt.bake"
    bl_label = "Ligar animação ao personagem"
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        st = context.scene.cs2rt
        src, tgt = st.source, st.target
        if not src or not tgt or src == tgt:
            self.report({"ERROR"}, "Escolhe dois esqueletos diferentes")
            return {"CANCELLED"}
        ad = src.animation_data
        if not ad or not ad.action:
            self.report({"ERROR"}, "O esqueleto CS2 não tem uma action ativa")
            return {"CANCELLED"}
        mapping = {p.target: p.source for p in st.pairs
                   if p.source in src.data.bones and p.target in tgt.data.bones}
        if not mapping:
            self.report({"ERROR"}, "Não há ossos ligados. Carrega primeiro em Mapear")
            return {"CANCELLED"}

        if context.object and context.object.mode != "OBJECT":
            bpy.ops.object.mode_set(mode="OBJECT")
        scene = context.scene
        old_frame = scene.frame_current
        start, end = (int(round(v)) for v in ad.action.frame_range)
        scene.frame_set(start)
        render = scene.render
        src_fps = src.get("cs2rt_fps") or render.fps / render.fps_base
        src["cs2rt_fps"] = src_fps               # lembra para voltar a ligar
        step = src_fps / st.fps                  # frames CS2 por frame final
        last = start + int(round((end - start) / step))
        render.fps, render.fps_base = st.fps, 1.0

        src_ref = src.matrix_world.copy()       # referência para o movimento do objeto
        tgt_mw = tgt.matrix_world.copy()
        tgt_inv = tgt_mw.inverted()
        tgt_rot = tgt_mw.to_quaternion()
        align = alignment(src, tgt, mapping)
        ratio = size_ratio(src, tgt, mapping)
        fixes = rest_corrections(src, tgt, mapping, align) if st.fix_rest else {}

        by_key = {key_of(t): t for t in mapping}
        hand = by_key.get("handr")
        weapon = by_key.get("wpn") if st.weapon_follow and hand else None
        moving = {by_key[k] for k in ("rootmotion", "root", "pelvis", "wpn") if k in by_key}
        guns = {t for k, t in by_key.items() if k.startswith("wpn")} if weapon else set()
        moving |= guns

        order = hierarchy(tgt)
        if weapon:  # a arma é calculada depois da mão
            late = guns | {c.name for n in guns for c in tgt.data.bones[n].children_recursive}
            order.sort(key=lambda b: b.name in late)

        if st.mute_constraints:
            for name in mapping:
                for con in tgt.pose.bones[name].constraints:
                    con.mute = True

        tgt.animation_data_create()
        if tgt.animation_data.action:
            tgt.animation_data.action.use_fake_user = True  # não perder a antiga
        action = bpy.data.actions.new(f"{ad.action.name}_{tgt.name}")
        action.use_fake_user = True
        tgt.animation_data.action = action

        previous = {}
        wm = context.window_manager
        wm.progress_begin(start, last + 1)
        try:
            for f in range(start, last + 1):
                t = min(start + (f - start) * step, end)
                scene.frame_set(int(t), subframe=t - int(t))
                src_mw = src.matrix_world.copy()
                pose = {}
                for bone in order:
                    pb = tgt.pose.bones[bone.name]
                    kw = {}
                    if bone.parent:
                        kw = {"parent_matrix": pose[bone.parent.name],
                              "parent_matrix_local": bone.parent.matrix_local}
                    s_name = mapping.get(bone.name)
                    if not s_name:
                        # osso sem par: mantém a pose que tiver
                        pose[bone.name] = bone.convert_local_to_pose(
                            pb.matrix_basis, bone.matrix_local, **kw)
                        continue

                    default = bone.convert_local_to_pose(Matrix(), bone.matrix_local, **kw)
                    s_bone = src.data.bones[s_name]
                    s_pose = src_mw @ src.pose.bones[s_name].matrix
                    s_rest = src_ref @ s_bone.matrix_local

                    delta = s_pose.to_quaternion() @ s_rest.to_quaternion().inverted()
                    delta = align @ delta @ align.inverted()
                    rot_w = (delta @ fixes.get(bone.name, Quaternion())
                             @ tgt_rot @ bone.matrix_local.to_quaternion())
                    rot = tgt_rot.inverted() @ rot_w

                    loc = default.to_translation()
                    if bone.name in guns:
                        s_hand = src_mw @ src.pose.bones[mapping[hand]].matrix
                        offset = align @ (s_pose.translation - s_hand.translation) * ratio
                        hand_w = tgt_mw @ pose[hand].translation
                        loc = tgt_inv @ (hand_w + offset)
                    elif bone.name in moving:
                        move = align @ (s_pose.translation - s_rest.translation) * ratio
                        loc = tgt_inv @ (tgt_mw @ bone.head_local + move)

                    wanted = Matrix.LocRotScale(loc, rot, default.to_scale())
                    basis = bone.convert_local_to_pose(
                        wanted, bone.matrix_local, invert=True, **kw)
                    b_loc, b_rot, _ = basis.decompose()

                    if pb.rotation_mode == "QUATERNION":
                        if bone.name in previous:
                            b_rot.make_compatible(previous[bone.name])
                        previous[bone.name] = b_rot.copy()
                        pb.rotation_quaternion = b_rot
                        path = "rotation_quaternion"
                    elif pb.rotation_mode == "AXIS_ANGLE":
                        axis, angle = b_rot.to_axis_angle()
                        pb.rotation_axis_angle = (angle, *axis)
                        path = "rotation_axis_angle"
                    else:
                        euler = b_rot.to_euler(pb.rotation_mode,
                                               *([previous[bone.name]] if bone.name in previous else []))
                        previous[bone.name] = euler.copy()
                        pb.rotation_euler = euler
                        path = "rotation_euler"
                    pb.keyframe_insert(path, frame=f, group=bone.name)

                    if bone.name in moving:
                        pb.location = b_loc
                        pb.keyframe_insert("location", frame=f, group=bone.name)
                    else:
                        pb.location = Vector()

                    pose[bone.name] = bone.convert_local_to_pose(
                        Matrix.LocRotScale(pb.location, b_rot, pb.scale),
                        bone.matrix_local, **kw)
                wm.progress_update(f)
        finally:
            wm.progress_end()

        scene.frame_start, scene.frame_end = start, last
        scene.frame_set(old_frame)
        self.report({"INFO"}, f"Criada a action '{action.name}' (frames {start}-{last}, {st.fps} fps)")
        return {"FINISHED"}


def weapon_root(obj, rig):
    """Objeto de topo da arma (ex.: o esqueleto por cima da malha)."""
    while obj.parent and obj.parent != rig:
        obj = obj.parent
    return obj


def find_bone(rig, key):
    return next((b.name for b in rig.data.bones if key_of(b.name) == key), "")


def release(obj):
    world = obj.matrix_world.copy()
    obj.parent = None
    obj.matrix_world = world


def missing_weapon_bones(src, tgt):
    """Ossos wpn* da animação CS2 que o personagem não tem (pais primeiro)."""
    have = {key_of(b.name) for b in tgt.data.bones}
    return [b.name for b in hierarchy(src)
            if key_of(b.name).startswith("wpn") and key_of(b.name) not in have]


class CS2RT_OT_make_bones(bpy.types.Operator):
    bl_idname = "cs2rt.make_bones"
    bl_label = "Criar ossos de arma / faca"
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        st = context.scene.cs2rt
        src, tgt = st.source, st.target
        if not src or not tgt or src == tgt:
            self.report({"ERROR"}, "Escolhe a animação CS2 e o personagem")
            return {"CANCELLED"}
        names = missing_weapon_bones(src, tgt)
        if not names:
            self.report({"INFO"}, "Não falta nenhum osso de arma")
            return {"CANCELLED"}
        mapping = {p.target: p.source for p in st.pairs
                   if p.source in src.data.bones and p.target in tgt.data.bones}
        s_hand = next((b.name for b in src.data.bones if key_of(b.name) == "handr"), "")
        t_hand = find_bone(tgt, "handr")
        if not s_hand or not t_hand:
            self.report({"ERROR"}, "Não encontro a mão direita nos dois esqueletos")
            return {"CANCELLED"}

        align = alignment(src, tgt, mapping)
        ratio = size_ratio(src, tgt, mapping)
        sm, tm = src.matrix_world.copy(), tgt.matrix_world.copy()
        inv, rot_inv = tm.inverted(), tm.to_quaternion().inverted()
        hand_src = sm @ src.data.bones[s_hand].head_local
        hand_tgt = tm @ tgt.data.bones[t_hand].head_local

        plan = []
        for name in names:
            b = src.data.bones[name]
            pos = hand_tgt + align @ (sm @ b.head_local - hand_src) * ratio
            rot = rot_inv @ align @ (sm @ b.matrix_local).to_quaternion()
            length = max(b.length * sm.to_scale().x * ratio, 0.02) / tm.to_scale().x
            parent = b.parent.name if b.parent else ""
            plan.append((name, parent, Matrix.LocRotScale(inv @ pos, rot, None), length))

        if context.object and context.object.mode != "OBJECT":
            bpy.ops.object.mode_set(mode="OBJECT")
        context.view_layer.objects.active = tgt
        bpy.ops.object.mode_set(mode="EDIT")
        edit = tgt.data.edit_bones
        created = {}
        for name, parent, matrix, length in plan:
            bone = edit.new(name)
            bone.head, bone.tail = (0, 0, 0), (0, length, 0)
            bone.matrix = matrix
            bone.use_deform = False
            if parent:
                p_name = created.get(parent) or next(
                    (e.name for e in edit if key_of(e.name) == key_of(parent)), "")
                bone.parent = edit.get(p_name)
            created[name] = bone.name
        bpy.ops.object.mode_set(mode="OBJECT")

        for s_name, t_name in created.items():
            pair = next((p for p in st.pairs if p.target == t_name), None) or st.pairs.add()
            pair.target, pair.source = t_name, s_name
        st.weapon_bone = find_bone(tgt, "wpn")
        self.report({"INFO"}, f"{len(created)} ossos criados. Carrega em 'Ligar animação'")
        return {"FINISHED"}


class CS2RT_OT_attach(bpy.types.Operator):
    bl_idname = "cs2rt.attach"
    bl_label = "Acoplar arma / faca"
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        st = context.scene.cs2rt
        rig = st.target
        if not rig or not st.weapon or st.weapon == rig:
            self.report({"ERROR"}, "Escolhe o personagem e a arma")
            return {"CANCELLED"}
        obj = weapon_root(st.weapon, rig)
        if obj == rig:
            self.report({"ERROR"}, "A arma não pode ser o próprio personagem")
            return {"CANCELLED"}
        bone = st.weapon_bone or find_bone(rig, "wpn")
        if bone not in rig.data.bones:
            self.report({"ERROR"}, "Osso não encontrado. Escolhe um no campo Osso")
            return {"CANCELLED"}

        if obj.parent:
            release(obj)
        for con in obj.constraints:
            con.mute = True
        context.view_layer.update()

        pb = rig.pose.bones[bone]
        bone_world = rig.matrix_world @ pb.matrix
        world = obj.matrix_world.copy()

        if st.weapon_snap:
            _, rot, _ = bone_world.decompose()
            scale = world.to_scale()
            world = Matrix.LocRotScale(bone_world.translation, rot, scale)
            # se a arma tiver o seu próprio osso wpn, alinha os dois
            if obj.type == "ARMATURE" and find_bone(obj, "wpn"):
                own = obj.data.bones[find_bone(obj, "wpn")].matrix_local
                own = Matrix.Diagonal((*scale, 1)) @ own
                loc, own_rot, _ = own.decompose()
                own = Matrix.LocRotScale(loc, own_rot, None)
                world = (Matrix.LocRotScale(bone_world.translation, rot, None)
                         @ own.inverted() @ Matrix.Diagonal((*scale, 1)))

        if st.weapon_tip:
            tip = find_bone(rig, "wpntip")
            meshes = [o for o in (obj, *obj.children_recursive) if o.type == "MESH"]
            if not tip or not meshes:
                self.report({"WARNING"}, "Sem osso wpnTip ou sem malha: lâmina não rodada")
            else:
                inv = obj.matrix_world.inverted()
                points = [inv @ o.matrix_world @ Vector(c) for o in meshes for c in o.bound_box]
                centre = sum(points, Vector()) / len(points)
                origin = bone_world.translation
                blade = world @ centre - origin
                wanted = rig.matrix_world @ rig.pose.bones[tip].head - origin
                if blade.length > 1e-6 and wanted.length > 1e-6:
                    turn = blade.rotation_difference(wanted).to_matrix().to_4x4()
                    world = (Matrix.Translation(origin) @ turn
                             @ Matrix.Translation(-origin) @ world)

        obj.parent = rig
        obj.parent_type = "BONE"
        obj.parent_bone = bone
        obj.matrix_parent_inverse = Matrix()
        # o Blender prende o objeto à cauda (tail) do osso
        parent_world = bone_world @ Matrix.Translation((0, pb.bone.length, 0))
        obj.matrix_basis = parent_world.inverted() @ world

        if obj.animation_data and obj.animation_data.action:
            self.report({"WARNING"}, "A arma tem animação própria, que pode afastá-la da mão")
        else:
            self.report({"INFO"}, f"'{obj.name}' acoplada a '{bone}'")
        return {"FINISHED"}


class CS2RT_OT_detach(bpy.types.Operator):
    bl_idname = "cs2rt.detach"
    bl_label = "Soltar arma"
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        st = context.scene.cs2rt
        if not st.weapon:
            return {"CANCELLED"}
        obj = weapon_root(st.weapon, st.target)
        context.view_layer.update()
        release(obj)
        return {"FINISHED"}


# ------------------------------------------------------------
# Interface
# ------------------------------------------------------------

class CS2RT_UL_pairs(bpy.types.UIList):
    def draw_item(self, context, layout, data, item, icon, active_data, active_prop, index=0, flt_flag=0):
        st = context.scene.cs2rt
        row = layout.split(factor=0.45)
        row.label(text=item.target, icon="BONE_DATA" if item.source else "ERROR")
        if st.source:
            row.prop_search(item, "source", st.source.data, "bones", text="")


class CS2RT_PT_panel(bpy.types.Panel):
    bl_label = "CS2 Retarget"
    bl_idname = "CS2RT_PT_panel"
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "CS2 Retarget"

    def draw(self, context):
        st = context.scene.cs2rt
        col = self.layout.column()
        col.prop(st, "fps")
        col.operator("cs2rt.import_anim", text="1. Importar animação (.gltf)", icon="IMPORT")
        col.prop(st, "source")
        col.prop(st, "target")
        col.separator()
        col.operator("cs2rt.automap", text="2. Mapear ossos", icon="BONE_DATA")
        if st.pairs:
            col.template_list("CS2RT_UL_pairs", "", st, "pairs", st, "index", rows=8)
        col.separator()
        col.prop(st, "fix_rest")
        col.prop(st, "weapon_follow")
        col.prop(st, "mute_constraints")
        row = col.row()
        row.scale_y = 1.5
        row.operator("cs2rt.bake", text="3. Ligar animação", icon="PLAY")

        box = self.layout.box().column()
        box.label(text="4. Arma / faca")
        if st.source and st.target:
            n = len(missing_weapon_bones(st.source, st.target))
            box.label(text=f"Ossos de arma em falta: {n}", icon="ERROR" if n else "CHECKMARK")
            if n:
                box.operator("cs2rt.make_bones", text="Criar esqueleto de arma / faca",
                             icon="BONE_DATA")
        box.prop(st, "weapon")
        if st.target:
            box.prop_search(st, "weapon_bone", st.target.data, "bones")
        box.prop(st, "weapon_snap")
        box.prop(st, "weapon_tip")
        row = box.row(align=True)
        row.operator("cs2rt.attach", text="Acoplar", icon="LINKED")
        row.operator("cs2rt.detach", text="Soltar", icon="UNLINKED")


CLASSES = (CS2RT_Pair, CS2RT_Settings, CS2RT_OT_import, CS2RT_OT_automap,
           CS2RT_OT_bake, CS2RT_OT_make_bones, CS2RT_OT_attach, CS2RT_OT_detach, CS2RT_UL_pairs, CS2RT_PT_panel)


def register():
    for cls in CLASSES:
        bpy.utils.register_class(cls)
    bpy.types.Scene.cs2rt = PointerProperty(type=CS2RT_Settings)


def unregister():
    del bpy.types.Scene.cs2rt
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)


if __name__ == "__main__":
    register()
